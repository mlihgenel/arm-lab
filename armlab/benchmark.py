"""Repeatable control-loop measurements (P5.1).

The control loop only appends one lightweight :class:`TickSample` tuple per tick into a bounded
:class:`TickRing` (no lock, no disk or network I/O). Readers copy the ring off the loop thread.

Statistics follow ``notes/validation/performance-benchmarks.md``:
- intervals and jitter come from consecutive monotonic ``t_s`` differences (ignoring ``dt_ms``,
  which worker command handling can reset) and each sample's own ``period_ms``;
- percentiles use the first sorted value covering at least ``q`` of the samples;
- unmeasured hardware or network fields stay ``None`` (JSON ``null``);
- identical inputs produce byte-for-byte identical reports.
"""

from __future__ import annotations

import math
import statistics
from collections import deque
from collections.abc import Sequence
from typing import Any, NamedTuple

DEFAULT_RING_SIZE = 4096  # ~68 s at 60 Hz; ~400 KB upper bound
REPORT_SCHEMA = 1
_COMPARE_META_KEYS = ("device", "cameras", "preview")


class TickSample(NamedTuple):
    """Raw timing sample emitted at the end of one worker tick."""

    seq: int
    t_s: float
    dt_ms: float | None
    tick_ms: float
    period_ms: float
    state: str
    phase: str | None


class TickRing:
    """Fixed-size lock-free ring buffer for raw control-loop tick samples."""

    def __init__(self, maxlen: int = DEFAULT_RING_SIZE) -> None:
        if maxlen < 1:
            raise ValueError("maxlen must be >= 1")
        self._buf: deque[TickSample] = deque(maxlen=maxlen)
        self._seq = 0

    def record(
        self,
        t_s: float,
        dt_ms: float | None,
        tick_ms: float,
        period_ms: float,
        state: str,
        phase: str | None,
    ) -> None:
        """Append one sample from the control loop thread (O(1), lock-free)."""
        self._seq += 1
        self._buf.append(TickSample(self._seq, t_s, dt_ms, tick_ms, period_ms, state, phase))

    def _snapshot(self) -> list[TickSample]:
        # A concurrent deque.append() from the worker thread can raise RuntimeError during
        # iteration; retry in the reader so the control loop never acquires a lock.
        for _ in range(64):
            try:
                return list(self._buf)
            except RuntimeError:
                continue
        return []

    def read(self, after: int = 0) -> tuple[list[TickSample], int, int]:
        """Return ``(samples, next_seq, dropped)`` for buffered samples with ``seq > after``.

        ``dropped`` counts samples strictly after ``after`` evicted before this read (always 0
        when ``after <= 0``, which starts from the oldest buffered sample).
        """
        snap = self._snapshot()
        if not snap:
            return [], max(0, after), 0
        oldest = snap[0].seq
        newest = snap[-1].seq
        if after <= 0:
            return snap, newest, 0
        dropped = max(0, oldest - (after + 1))
        samples = [s for s in snap if s.seq > after]
        return samples, max(after, newest), dropped


# ---------------------------------------------------------------- statistics & reports


def percentile_first(values: Sequence[float], q: float) -> float | None:
    """First sorted value covering at least fraction ``q`` of ``values`` (None when empty)."""
    if not 0.0 < q <= 1.0:
        raise ValueError(f"q must be in (0, 1], got {q!r}")
    if not values:
        return None
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, math.ceil(q * len(ordered)) - 1))
    return float(ordered[idx])


def _round_opt(value: float | None, digits: int = 3) -> float | None:
    return None if value is None else round(value, digits)


def phase_name(state: str, phase: str | None) -> str:
    """Group a tick's ``(state, phase)`` into a stable benchmark phase label."""
    s = state.upper()
    if s == "SAVING" or phase == "saving":
        return "saving"
    if s == "RECORDING":
        return "recording" if phase in (None, "recording") else f"recording:{phase}"
    if s == "TELEOP":
        return "teleop"
    if s == "DISCONNECTED":
        return "disconnected"
    if s in ("IDLE", "READY"):
        return "idle"
    return s.lower()


def _save_durations_from_samples(samples: Sequence[TickSample]) -> list[float]:
    """One duration (seconds) per contiguous run of ``saving`` samples, from ``t_s``."""
    durations: list[float] = []
    run_start: TickSample | None = None
    run_end: TickSample | None = None

    def finish(next_sample: TickSample | None) -> None:
        nonlocal run_start, run_end
        if run_start is None or run_end is None:
            return
        if run_end is not run_start:
            durations.append(max(0.0, run_end.t_s - run_start.t_s))
        elif next_sample is not None and next_sample.seq == run_end.seq + 1:
            durations.append(max(0.0, next_sample.t_s - run_start.t_s))
        else:
            durations.append(0.0)
        run_start = run_end = None

    for s in samples:
        if phase_name(s.state, s.phase) == "saving":
            if run_start is None:
                run_start = s
            run_end = s
        elif run_start is not None:
            finish(s)
    finish(None)
    return durations


def _summarize_phase(runs: list[list[TickSample]]) -> dict[str, Any]:
    items = [s for run in runs for s in run]
    ticks_ms = [s.tick_ms for s in items]
    # Drop the first sample of each contiguous phase run from period/target/jitter/mean_hz:
    # the transition tick still carries the previous state's period_ms.
    steady_runs = [run[1:] for run in runs if len(run) > 1]
    steady = [s for run in steady_runs for s in run]
    periods = sorted({round(s.period_ms, 3) for s in steady if s.period_ms > 0})
    mixed_period = len(periods) > 1
    target_hz = round(1000.0 / periods[0], 2) if len(periods) == 1 else None

    jitters_ms: list[float] = []
    span_s = 0.0
    interval_count = 0
    for run in steady_runs:
        for prev, curr in zip(run, run[1:], strict=False):
            if curr.seq != prev.seq + 1 or curr.t_s < prev.t_s:
                continue
            dt_s = curr.t_s - prev.t_s
            span_s += dt_s
            interval_count += 1
            if curr.period_ms > 0:
                jitters_ms.append(abs(dt_s * 1000.0 - curr.period_ms))

    mean_hz = round(interval_count / span_s, 2) if interval_count > 0 and span_s > 0 else None
    return {
        "sample_count": len(items),
        "interval_count": interval_count,
        "duration_s": round(span_s, 3) if interval_count > 0 else None,
        "target_hz": target_hz,
        "mixed_period": mixed_period,
        "periods_ms": periods,
        "mean_hz": mean_hz,
        "jitter_p50_ms": _round_opt(percentile_first(jitters_ms, 0.50)),
        "jitter_p95_ms": _round_opt(percentile_first(jitters_ms, 0.95)),
        "jitter_p99_ms": _round_opt(percentile_first(jitters_ms, 0.99)),
        "jitter_max_ms": _round_opt(max(jitters_ms) if jitters_ms else None),
        "tick_p50_ms": _round_opt(percentile_first(ticks_ms, 0.50)),
        "tick_p95_ms": _round_opt(percentile_first(ticks_ms, 0.95)),
        "tick_p99_ms": _round_opt(percentile_first(ticks_ms, 0.99)),
        "tick_max_ms": _round_opt(max(ticks_ms) if ticks_ms else None),
    }


def _nums(records: Sequence[dict[str, Any]], key: str) -> list[float]:
    return [float(r[key]) for r in records if isinstance(r.get(key), (int, float))]


def summarize_samples(
    samples: Sequence[TickSample],
    *,
    dropped: int = 0,
    host_samples: Sequence[dict[str, Any]] = (),
    save_s: Sequence[float] | None = None,
) -> dict[str, Any]:
    """Summarize raw tick samples by phase alongside host, worker and save measurements."""
    runs_by_phase: dict[str, list[list[TickSample]]] = {}
    prev_phase: str | None = None
    prev_seq: int | None = None
    for sample in samples:
        name = phase_name(sample.state, sample.phase)
        if name == prev_phase and prev_seq is not None and sample.seq == prev_seq + 1:
            runs_by_phase[name][-1].append(sample)
        else:
            runs_by_phase.setdefault(name, []).append([sample])
        prev_phase = name
        prev_seq = sample.seq

    phases = {name: _summarize_phase(runs_by_phase[name]) for name in sorted(runs_by_phase)}

    cpu_agent = _nums(host_samples, "cpu_agent_pct")
    cpu_total = _nums(host_samples, "cpu_total_pct")
    temps = _nums(host_samples, "temp_c")
    rss_peaks = _nums(host_samples, "rss_peak_mb")
    w_tick = _nums(host_samples, "worker_tick_p99_ms")
    w_jitter = _nums(host_samples, "worker_tick_jitter_p99_ms")
    w_late = _nums(host_samples, "worker_max_tick_late_ms")
    raw_saves = _save_durations_from_samples(samples) if save_s is None else save_s
    saves = [float(v) for v in raw_saves]

    return {
        "total_samples": len(samples),
        "dropped_samples": int(dropped),
        "phases": phases,
        "host": {
            "cpu_agent_pct": round(statistics.median(cpu_agent), 2) if cpu_agent else None,
            "cpu_total_pct": round(statistics.median(cpu_total), 2) if cpu_total else None,
            "peak_rss_mb": round(max(rss_peaks), 2) if rss_peaks else None,
            "temp_c_max": round(max(temps), 1) if temps else None,
        },
        "worker_metrics": {
            "tick_p99_ms": round(max(w_tick), 2) if w_tick else None,
            "tick_jitter_p99_ms": round(max(w_jitter), 2) if w_jitter else None,
            "max_tick_late_ms": round(max(w_late), 2) if w_late else None,
        },
        "save_s": {
            "count": len(saves),
            "p50": _round_opt(percentile_first(saves, 0.50)),
            "p99": _round_opt(percentile_first(saves, 0.99)),
            "max": _round_opt(max(saves) if saves else None),
        },
        # Explicitly unmeasured in P5.1; kept in the schema as null.
        "network": {"tunnel_bytes_per_s": None},
        "cameras": {"drop_by_camera": None},
    }


def build_report(
    *,
    meta: dict[str, Any],
    summary: dict[str, Any],
    simulation: bool,
    ok: bool = True,
    truncated: bool = False,
    notes: Sequence[str] = (),
) -> dict[str, Any]:
    """Assemble a JSON-serializable benchmark report with explicit simulation/truncation flags."""
    return {
        "schema_version": REPORT_SCHEMA,
        "simulation": bool(simulation),
        "ok": bool(ok),
        "truncated": bool(truncated),
        "meta": dict(meta),
        "summary": summary,
        "notes": list(notes),
    }


def _delta(base: float | None, cand: float | None) -> dict[str, float | None]:
    delta = round(cand - base, 3) if base is not None and cand is not None else None
    return {"baseline": base, "candidate": cand, "delta": delta}


def compare_reports(baseline: dict[str, Any], candidate: dict[str, Any]) -> dict[str, Any]:
    """Compare two benchmark reports after verifying they share comparable conditions."""
    if bool(baseline.get("simulation")) != bool(candidate.get("simulation")):
        raise ValueError("cannot compare reports with different simulation flags")
    base_meta = baseline.get("meta") or {}
    cand_meta = candidate.get("meta") or {}
    for key in _COMPARE_META_KEYS:
        if base_meta.get(key) != cand_meta.get(key):
            raise ValueError(
                f"cannot compare reports with different {key}: "
                f"{base_meta.get(key)!r} vs {cand_meta.get(key)!r}"
            )

    warnings: list[str] = []
    for label, rep in (("baseline", baseline), ("candidate", candidate)):
        if rep.get("truncated"):
            warnings.append(f"{label} run was truncated")
        if rep.get("ok") is False:
            warnings.append(f"{label} run did not complete cleanly")

    b_sum = baseline.get("summary") or {}
    c_sum = candidate.get("summary") or {}
    b_phases = b_sum.get("phases") or {}
    c_phases = c_sum.get("phases") or {}

    phases_diff: dict[str, dict[str, dict[str, float | None]]] = {}
    for name in sorted(set(b_phases) | set(c_phases)):
        bp = b_phases.get(name) or {}
        cp = c_phases.get(name) or {}
        phases_diff[name] = {
            metric: _delta(bp.get(metric), cp.get(metric))
            for metric in ("mean_hz", "jitter_p99_ms", "tick_p99_ms")
        }

    b_host = b_sum.get("host") or {}
    c_host = c_sum.get("host") or {}
    return {
        "schema_version": REPORT_SCHEMA,
        "simulation": bool(baseline.get("simulation")),
        "warnings": warnings,
        "phases": phases_diff,
        "host": {
            "cpu_agent_pct": _delta(b_host.get("cpu_agent_pct"), c_host.get("cpu_agent_pct")),
            "peak_rss_mb": _delta(b_host.get("peak_rss_mb"), c_host.get("peak_rss_mb")),
        },
        "dropped_samples": _delta(b_sum.get("dropped_samples"), c_sum.get("dropped_samples")),
    }
