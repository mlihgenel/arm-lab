"""Read-only control-loop benchmark (P5.1): mock by default, or attach to a running agent.

Never sends motion, recording, delete, or control-take commands. With ``--attach``, the operator
drives phases (idle, teleop, recording, saving) from the panel while this command only reads
``/api/config``, ``/api/status`` and ``/api/benchmark/samples`` through a paired viewer tab.
"""

from __future__ import annotations

import argparse
import http.cookiejar
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from armlab import benchmark, paths
from armlab.config import port_number
from armlab.web.sessions import PANEL_HEADER, PANEL_PROTOCOL, TAB_HEADER

RESERVED_PORTS = frozenset({8000, 8765})
DEFAULT_MOCK_DURATION_S = 5.0
DEFAULT_ATTACH_DURATION_S = 60.0
POLL_INTERVAL_S = 1.0
STARTUP_TIMEOUT_S = 15.0


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--attach",
        action="store_true",
        help="observe a running agent read-only instead of starting a temporary mock agent",
    )
    parser.add_argument(
        "--port",
        type=port_number,
        default=None,
        help="running agent port (used with --attach; default: running agent or 8000)",
    )
    parser.add_argument(
        "--duration",
        type=float,
        default=None,
        help="measurement duration in seconds (default: 5 in mock, 60 with --attach)",
    )
    parser.add_argument(
        "--warmup",
        type=float,
        default=0.0,
        help="initial seconds to discard before recording samples (default: 0)",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="write the JSON report (or comparison) to this path",
    )
    parser.add_argument(
        "--compare",
        nargs=2,
        metavar=("BASELINE", "CANDIDATE"),
        help="compare two JSON benchmark reports and exit",
    )


def _pick_free_port() -> int:
    for _ in range(32):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            port = int(sock.getsockname()[1])
        if port not in RESERVED_PORTS:
            return port
    raise RuntimeError("could not allocate a free local port")


def _read_credential(port: int, state_dir: Path | None = None) -> tuple[str, str]:
    folder = state_dir if state_dir is not None else paths.state_dir()
    credential = json.loads((folder / f"panel-{port}.key").read_text(encoding="utf-8"))
    host, key = credential["host"], credential["key"]
    if host not in ("127.0.0.1", "localhost", "[::1]"):
        raise ValueError("invalid agent address")
    if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", key):
        raise ValueError("invalid local panel key")
    return host, key


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class _ViewerClient:
    """Paired read-only viewer session using the agent's standard pairing flow."""

    def __init__(self, port: int, *, state_dir: Path | None = None, timeout: float = 5.0) -> None:
        self._timeout = timeout
        host, key = _read_credential(port, state_dir)
        self._base = f"http://{host}:{port}"
        visible = f"{host}:{port}"
        jar = http.cookiejar.CookieJar()
        self._opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            _NoRedirect(),
            urllib.request.HTTPCookieProcessor(jar),
        )
        pair_req = urllib.request.Request(
            f"{self._base}/api/pairing",
            data=json.dumps({"host": visible}).encode(),
            headers={PANEL_HEADER: key, "Content-Type": "application/json"},
        )
        with self._opener.open(pair_req, timeout=timeout) as resp:
            pair = json.load(resp)
        ticket = pair.get("ticket")
        if pair.get("panel_protocol") != PANEL_PROTOCOL or not isinstance(ticket, str):
            raise ValueError("incompatible agent panel protocol")

        sess_req = urllib.request.Request(
            f"{self._base}/api/session",
            data=json.dumps({"ticket": ticket}).encode(),
            headers={"Origin": self._base, "Content-Type": "application/json"},
        )
        with self._opener.open(sess_req, timeout=timeout) as resp:
            session = json.load(resp)
        tab = session.get("tab")
        if not isinstance(tab, str) or not tab:
            raise ValueError("failed to open viewer tab")
        self._tab = tab

    def get(self, path: str) -> dict[str, Any]:
        req = urllib.request.Request(
            f"{self._base}{path}",
            headers={TAB_HEADER: self._tab, "Sec-Fetch-Site": "same-origin"},
        )
        with self._opener.open(req, timeout=self._timeout) as resp:
            return json.load(resp)


def _measure_record_overhead_us(calls: int = 2000) -> float:
    ring = benchmark.TickRing(maxlen=benchmark.DEFAULT_RING_SIZE)
    t0 = time.perf_counter()
    for i in range(calls):
        ring.record(i * 0.016, 16.6, 0.5, 16.667, "IDLE", None)
    return round((time.perf_counter() - t0) * 1e6 / calls, 3)


def _camera_meta(config: dict[str, Any]) -> dict[str, str]:
    raw = config.get("cameras")
    if not isinstance(raw, dict):
        return {}
    out: dict[str, str] = {}
    for name, cam in sorted(raw.items()):
        if isinstance(cam, dict):
            w, h, fps = cam.get("width"), cam.get("height"), cam.get("fps")
            if w and h and fps:
                out[str(name)] = f"{w}x{h}@{fps}"
            else:
                out[str(name)] = "configured"
    return out


def _sample_from_dict(item: dict[str, Any]) -> benchmark.TickSample:
    return benchmark.TickSample(
        seq=int(item["seq"]),
        t_s=float(item["t_s"]),
        dt_ms=None if item.get("dt_ms") is None else float(item["dt_ms"]),
        tick_ms=float(item["tick_ms"]),
        period_ms=float(item["period_ms"]),
        state=str(item["state"]),
        phase=None if item.get("phase") is None else str(item["phase"]),
    )


def _host_record(status: dict[str, Any], batch: dict[str, Any]) -> dict[str, Any]:
    host = status.get("host") or {}
    metrics = status.get("metrics") or {}
    return {
        "cpu_agent_pct": host.get("cpu_agent_pct"),
        "cpu_total_pct": host.get("cpu_total_pct"),
        "temp_c": host.get("temp_c"),
        "rss_peak_mb": batch.get("rss_peak_mb"),
        "worker_tick_p99_ms": metrics.get("tick_p99_ms"),
        "worker_tick_jitter_p99_ms": metrics.get("tick_jitter_p99_ms"),
        "worker_max_tick_late_ms": metrics.get("max_tick_late_ms"),
    }


def _safe_error_label(exc: BaseException) -> str:
    """Only exception class name (and HTTP status code), never paths, keys, or bodies."""
    name = type(exc).__name__
    if isinstance(exc, urllib.error.HTTPError):
        return f"{name} {exc.code}"
    return name


def collect(
    client: Any,
    *,
    duration_s: float,
    warmup_s: float = 0.0,
    poll_s: float = POLL_INTERVAL_S,
    simulation: bool,
    clock=time.monotonic,
    sleep=time.sleep,
) -> dict[str, Any]:
    """Poll read-only endpoints until ``warmup_s + duration_s`` elapses or interrupted."""
    config = client.get("/api/config")
    status = client.get("/api/status")
    versions = status.get("versions") or {}
    meta: dict[str, Any] = {
        "agent_version": versions.get("agent"),
        "lerobot_version": versions.get("lerobot"),
        "device": config.get("name"),
        "cameras": _camera_meta(config),
        "preview": (status.get("camera") or {}).get("preview"),
        "warmup_s": float(warmup_s),
        "duration_s": float(duration_s),
        "record_overhead_us": _measure_record_overhead_us(),
    }

    init = client.get("/api/benchmark/samples?after=0")
    cursor = int(init.get("next_seq", 0))
    generation = init.get("generation")

    samples: list[benchmark.TickSample] = []
    host_samples: list[dict[str, Any]] = []
    notes: list[str] = []
    dropped = 0
    ok = True
    truncated = False

    start_t = clock()
    warmup_end = start_t + max(0.0, warmup_s)
    end_t = warmup_end + max(0.0, duration_s)

    try:
        while clock() < end_t:
            remaining = end_t - clock()
            if remaining > 0:
                sleep(min(poll_s, remaining))
            batch = client.get(f"/api/benchmark/samples?after={cursor}")
            cur_gen = batch.get("generation")
            if generation is not None and cur_gen is not None and cur_gen != generation:
                notes.append(f"agent generation changed ({generation} -> {cur_gen}); cursor reset")
                generation = cur_gen
                cursor = 0
                batch = client.get("/api/benchmark/samples?after=0")
            elif generation is None:
                generation = cur_gen
            cursor = int(batch.get("next_seq", cursor))

            status = client.get("/api/status")
            if clock() >= warmup_end:
                samples.extend(_sample_from_dict(s) for s in batch.get("samples") or [])
                dropped += int(batch.get("dropped", 0))
                host_samples.append(_host_record(status, batch))
    except KeyboardInterrupt:
        truncated = True
        notes.append("interrupted by user")
    except (OSError, urllib.error.URLError, ValueError) as exc:
        ok = False
        truncated = True
        notes.append(f"agent connection lost during measurement ({_safe_error_label(exc)})")

    summary = benchmark.summarize_samples(samples, dropped=dropped, host_samples=host_samples)
    return benchmark.build_report(
        meta=meta,
        summary=summary,
        simulation=simulation,
        ok=ok,
        truncated=truncated,
        notes=notes,
    )


def _wait_for_mock_agent(proc: subprocess.Popen, port: int, state_dir: Path) -> None:
    key_path = state_dir / f"panel-{port}.key"
    deadline = time.monotonic() + STARTUP_TIMEOUT_S
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"temporary mock agent exited early (code {proc.returncode})")
        if key_path.is_file():
            try:
                with opener.open(f"http://127.0.0.1:{port}/api/health", timeout=1.0) as resp:
                    if resp.status == 200:
                        return
            except OSError:
                pass
        time.sleep(0.05)
    raise RuntimeError("temporary mock agent did not become ready in time")


def _run_mock(duration_s: float, warmup_s: float) -> dict[str, Any]:
    port = _pick_free_port()
    with tempfile.TemporaryDirectory(prefix="armlab-bench-") as tmp:
        root = Path(tmp)
        state_dir = root / "state"
        env = {
            **os.environ,
            "ARMLAB_CONFIG_DIR": str(root / "config"),
            "ARMLAB_DATA_DIR": str(root / "data"),
            "ARMLAB_STATE_DIR": str(state_dir),
        }
        proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "armlab.agent",
                "--device",
                "mock",
                "--port",
                str(port),
                "--log-dir",
                "",
            ],
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            _wait_for_mock_agent(proc, port, state_dir)
            client = _ViewerClient(port, state_dir=state_dir)
            poll = min(POLL_INTERVAL_S, max(0.1, duration_s / 2.0))
            return collect(
                client, duration_s=duration_s, warmup_s=warmup_s, poll_s=poll, simulation=True
            )
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5.0)


def _unmeasured_fields(summary: dict[str, Any]) -> list[str]:
    host = summary.get("host") or {}
    net = summary.get("network") or {}
    cams = summary.get("cameras") or {}
    checks = (
        ("cpu_agent_pct", host.get("cpu_agent_pct")),
        ("cpu_total_pct", host.get("cpu_total_pct")),
        ("peak_rss_mb", host.get("peak_rss_mb")),
        ("temp_c_max", host.get("temp_c_max")),
        ("tunnel_bytes_per_s", net.get("tunnel_bytes_per_s")),
        ("camera_drop_by_camera", cams.get("drop_by_camera")),
    )
    return [name for name, val in checks if val is None]


def format_summary(report: dict[str, Any]) -> str:
    meta = report.get("meta") or {}
    summary = report.get("summary") or {}
    tags: list[str] = []
    if report.get("simulation"):
        tags.append("simulation")
    if report.get("ok") is False:
        tags.append("failed")
    if report.get("truncated"):
        tags.append("truncated")
    tag_text = f" ({', '.join(tags)})" if tags else ""
    lines = [
        f"armlab benchmark{tag_text}",
        f"  device: {meta.get('device') or '?'}  preview: {meta.get('preview') or '?'}  "
        f"samples: {summary.get('total_samples', 0)}  dropped: {summary.get('dropped_samples', 0)}",
    ]
    if meta.get("record_overhead_us") is not None:
        lines.append(f"  ring record cost: {meta['record_overhead_us']} us/call")
    phases = summary.get("phases") or {}
    if not phases:
        lines.append("  no phase samples collected")
    for name, stats in phases.items():
        hz = "n/a" if stats.get("mean_hz") is None else f"{stats['mean_hz']:.2f} Hz"
        if stats.get("mixed_period"):
            target = "mixed period"
        elif stats.get("target_hz") is not None:
            target = f"target {stats['target_hz']:.2f} Hz"
        else:
            target = "target n/a"
        jit = "n/a" if stats.get("jitter_p99_ms") is None else f"{stats['jitter_p99_ms']:.3f} ms"
        tick = "n/a" if stats.get("tick_p99_ms") is None else f"{stats['tick_p99_ms']:.3f} ms"
        lines.append(
            f"  {name:12} {hz} ({target}) | jitter p99 {jit} (target <= 5 ms, guideline) "
            f"| tick p99 {tick} | n={stats.get('sample_count', 0)}"
        )
    host = summary.get("host") or {}
    host_parts = []
    if host.get("cpu_agent_pct") is not None:
        host_parts.append(f"cpu_agent={host['cpu_agent_pct']}%")
    if host.get("peak_rss_mb") is not None:
        host_parts.append(f"peak_rss={host['peak_rss_mb']} MB")
    if host.get("temp_c_max") is not None:
        host_parts.append(f"temp_max={host['temp_c_max']} C")
    if host_parts:
        lines.append("  host: " + "  ".join(host_parts))
    missing = _unmeasured_fields(summary)
    if missing:
        lines.append("  unmeasured: " + ", ".join(missing))
    for note in report.get("notes") or []:
        lines.append(f"  note: {note}")
    return "\n".join(lines)


def format_comparison(diff: dict[str, Any]) -> str:
    tag = " (simulation)" if diff.get("simulation") else ""
    lines = [f"armlab benchmark compare{tag}"]
    for name, metrics in (diff.get("phases") or {}).items():
        parts = []
        for key, vals in metrics.items():
            delta = vals.get("delta")
            d_str = "n/a" if delta is None else f"{delta:+.3f}"
            parts.append(f"{key}: {vals.get('baseline')} -> {vals.get('candidate')} ({d_str})")
        lines.append(f"  {name:12} " + " | ".join(parts))
    for warning in diff.get("warnings") or []:
        lines.append(f"  warning: {warning}")
    return "\n".join(lines)


def _write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _resolve_attach_port(port: int | None) -> int:
    if port is not None:
        return port
    from armlab.cli.daemon import _read_pid

    running = _read_pid()
    return int(running["port"]) if running is not None else 8000


def run(args: argparse.Namespace) -> int:
    if args.compare:
        try:
            base = json.loads(Path(args.compare[0]).read_text(encoding="utf-8"))
            cand = json.loads(Path(args.compare[1]).read_text(encoding="utf-8"))
            diff = benchmark.compare_reports(base, cand)
        except (OSError, ValueError, TypeError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        print(format_comparison(diff))
        if args.out is not None:
            _write_json(args.out, diff)
        return 0

    warmup_s = max(0.0, float(args.warmup))
    if args.attach:
        duration_s = (
            DEFAULT_ATTACH_DURATION_S if args.duration is None else max(0.0, float(args.duration))
        )
        try:
            port = _resolve_attach_port(args.port)
            client = _ViewerClient(port)
            report = collect(client, duration_s=duration_s, warmup_s=warmup_s, simulation=False)
        except (OSError, ValueError, urllib.error.URLError) as exc:
            print(f"error: cannot attach to agent ({exc})", file=sys.stderr)
            return 1
    else:
        duration_s = (
            DEFAULT_MOCK_DURATION_S if args.duration is None else max(0.0, float(args.duration))
        )
        try:
            report = _run_mock(duration_s, warmup_s)
        except (OSError, RuntimeError, ValueError, urllib.error.URLError) as exc:
            print(f"error: mock benchmark failed ({exc})", file=sys.stderr)
            return 1

    print(format_summary(report))
    if args.out is not None:
        _write_json(args.out, report)
    return 0 if report.get("ok", True) else 1
