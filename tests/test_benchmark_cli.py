"""CLI tests for `armlab benchmark`: mock default, read-only attach, generation reset, compare."""

from __future__ import annotations

import json

from armlab import benchmark
from armlab.cli import main as cli_main


def test_benchmark_cli_mock_default_writes_simulation_report_and_cleans_up(
    tmp_path, monkeypatch, capsys
):
    # Point user dirs at empty folders to prove mock mode never touches them.
    for var in ("ARMLAB_CONFIG_DIR", "ARMLAB_DATA_DIR", "ARMLAB_STATE_DIR"):
        d = tmp_path / var.lower()
        d.mkdir()
        monkeypatch.setenv(var, str(d))

    out = tmp_path / "report.json"
    code = cli_main(["benchmark", "--duration", "0.5", "--out", str(out)])
    captured = capsys.readouterr()

    assert code == 0, captured.err
    assert out.is_file()
    raw = out.read_text(encoding="utf-8")
    report = json.loads(raw)
    assert report["schema_version"] == 1
    assert report["simulation"] is True
    assert report["ok"] is True
    assert report["truncated"] is False
    assert report["summary"]["total_samples"] > 0
    assert "disconnected" in report["summary"]["phases"]
    assert report["summary"]["phases"]["disconnected"]["mixed_period"] is False
    assert report["meta"]["record_overhead_us"] > 0
    # No secrets or user dirs leaked into the report.
    assert "panel-" not in raw and "X-ArmLab" not in raw
    assert str(tmp_path) not in raw
    # User dirs remained completely empty.
    for var in ("ARMLAB_CONFIG_DIR", "ARMLAB_DATA_DIR", "ARMLAB_STATE_DIR"):
        assert list((tmp_path / var.lower()).iterdir()) == []
    # Terminal summary shows simulation, Hz, jitter guideline and unmeasured fields.
    assert "simulation" in captured.out.lower()
    assert "Hz" in captured.out
    assert "<= 5 ms" in captured.out
    assert "unmeasured" in captured.out.lower()


def test_collect_resets_cursor_on_generation_change_and_accumulates_dropped():
    from armlab.cli import benchmark as bench_cli

    calls: list[str] = []
    polls = iter(
        [
            # initial cursor sync
            {
                "generation": 0,
                "next_seq": 10,
                "dropped": 0,
                "rss_peak_mb": 100.0,
                "samples": [],
            },
            # poll 1: generation 0, 2 samples + 1 dropped
            {
                "generation": 0,
                "next_seq": 12,
                "dropped": 1,
                "rss_peak_mb": 102.0,
                "samples": [
                    {
                        "seq": 11,
                        "t_s": 1.00,
                        "dt_ms": 20.0,
                        "tick_ms": 0.5,
                        "period_ms": 20.0,
                        "state": "IDLE",
                        "phase": None,
                    },
                    {
                        "seq": 12,
                        "t_s": 1.02,
                        "dt_ms": 20.0,
                        "tick_ms": 0.6,
                        "period_ms": 20.0,
                        "state": "IDLE",
                        "phase": None,
                    },
                ],
            },
            # poll 2: agent changed generation to 1!
            {
                "generation": 1,
                "next_seq": 2,
                "dropped": 0,
                "rss_peak_mb": 104.0,
                "samples": [],
            },
            # re-read after cursor reset to 0
            {
                "generation": 1,
                "next_seq": 2,
                "dropped": 2,
                "rss_peak_mb": 105.0,
                "samples": [
                    {
                        "seq": 1,
                        "t_s": 2.00,
                        "dt_ms": None,
                        "tick_ms": 0.4,
                        "period_ms": 20.0,
                        "state": "TELEOP",
                        "phase": "follow",
                    },
                    {
                        "seq": 2,
                        "t_s": 2.02,
                        "dt_ms": 20.0,
                        "tick_ms": 0.5,
                        "period_ms": 20.0,
                        "state": "TELEOP",
                        "phase": "follow",
                    },
                ],
            },
        ]
    )

    class FakeClient:
        def get(self, path: str) -> dict:
            calls.append(path)
            if path == "/api/config":
                return {"name": "mock", "cameras": {}}
            if path == "/api/status":
                return {
                    "versions": {"agent": "0.1", "lerobot": None},
                    "camera": {"preview": "off"},
                    "host": {"cpu_agent_pct": 5.0, "cpu_total_pct": None, "temp_c": None},
                    "metrics": {},
                    "job": {"phase": None, "save_elapsed_s": None},
                }
            if path.startswith("/api/benchmark/samples"):
                return next(polls)
            raise AssertionError(f"unexpected path: {path}")

    now = [0.0]

    def clock() -> float:
        return now[0]

    def sleep(dt: float) -> None:
        now[0] += dt

    report = bench_cli.collect(
        FakeClient(),
        duration_s=2.0,
        warmup_s=0.0,
        poll_s=1.0,
        simulation=False,
        clock=clock,
        sleep=sleep,
    )
    assert report["summary"]["dropped_samples"] == 3
    assert report["summary"]["total_samples"] == 4
    assert "idle" in report["summary"]["phases"] and "teleop" in report["summary"]["phases"]
    assert any("generation" in n for n in report["notes"])
    # Verify cursor actually reset to after=0 when generation changed.
    sample_calls = [c for c in calls if c.startswith("/api/benchmark/samples")]
    assert sample_calls[-1] == "/api/benchmark/samples?after=0"
    # Read-only: never touched any mutating route.
    assert not any(
        bad in c for c in calls for bad in ("/api/cmd", "/api/session/take", "/api/estop")
    )


def test_collect_handles_keyboard_interrupt_as_truncated():
    from armlab.cli import benchmark as bench_cli

    poll_n = [0]

    class InterruptClient:
        def get(self, path: str) -> dict:
            if path == "/api/config":
                return {"name": "mock", "cameras": {}}
            if path == "/api/status":
                return {
                    "versions": {"agent": "0.1", "lerobot": None},
                    "camera": {"preview": "off"},
                    "host": {"cpu_agent_pct": 3.0, "cpu_total_pct": None, "temp_c": None},
                    "metrics": {},
                    "job": {"phase": None, "save_elapsed_s": None},
                }
            poll_n[0] += 1
            if poll_n[0] == 1:
                return {"generation": 0, "next_seq": 0, "dropped": 0, "samples": []}
            if poll_n[0] == 2:
                return {
                    "generation": 0,
                    "next_seq": 2,
                    "dropped": 0,
                    "rss_peak_mb": 90.0,
                    "samples": [
                        {
                            "seq": 1,
                            "t_s": 1.0,
                            "dt_ms": None,
                            "tick_ms": 0.5,
                            "period_ms": 20.0,
                            "state": "IDLE",
                            "phase": None,
                        },
                        {
                            "seq": 2,
                            "t_s": 1.02,
                            "dt_ms": 20.0,
                            "tick_ms": 0.5,
                            "period_ms": 20.0,
                            "state": "IDLE",
                            "phase": None,
                        },
                    ],
                }
            raise KeyboardInterrupt

    now = [0.0]
    report = bench_cli.collect(
        InterruptClient(),
        duration_s=10.0,
        poll_s=1.0,
        simulation=False,
        clock=lambda: now[0],
        sleep=lambda dt: now.__setitem__(0, now[0] + dt),
    )
    assert report["truncated"] is True
    assert report["ok"] is True
    assert report["summary"]["total_samples"] == 2
    assert any("interrupted" in n for n in report["notes"])


def test_benchmark_cli_compare_prints_diff_and_rejects_mismatch(tmp_path, capsys):
    meta = {"device": "mock", "cameras": {}, "preview": "off", "agent_version": "0.1"}
    r1 = benchmark.build_report(
        meta=meta,
        summary=benchmark.summarize_samples(
            [
                benchmark.TickSample(1, 0.0, None, 1.0, 20.0, "IDLE", None),
                benchmark.TickSample(2, 0.020, 20.0, 1.0, 20.0, "IDLE", None),
                benchmark.TickSample(3, 0.042, 22.0, 1.0, 20.0, "IDLE", None),
            ]
        ),
        simulation=True,
    )
    r2 = benchmark.build_report(
        meta=meta,
        summary=benchmark.summarize_samples(
            [
                benchmark.TickSample(1, 0.0, None, 0.8, 20.0, "IDLE", None),
                benchmark.TickSample(2, 0.020, 20.0, 0.8, 20.0, "IDLE", None),
                benchmark.TickSample(3, 0.040, 20.0, 0.8, 20.0, "IDLE", None),
            ]
        ),
        simulation=True,
    )
    r_bad = benchmark.build_report(
        meta={**meta, "preview": "normal"},
        summary=r2["summary"],
        simulation=True,
    )
    p1, p2, p_bad = tmp_path / "a.json", tmp_path / "b.json", tmp_path / "bad.json"
    p1.write_text(json.dumps(r1), encoding="utf-8")
    p2.write_text(json.dumps(r2), encoding="utf-8")
    p_bad.write_text(json.dumps(r_bad), encoding="utf-8")

    assert cli_main(["benchmark", "--compare", str(p1), str(p2)]) == 0
    out = capsys.readouterr().out
    assert "idle" in out and "-2.0" in out

    assert cli_main(["benchmark", "--compare", str(p1), str(p_bad)]) == 1
    err = capsys.readouterr().err
    assert "preview" in err


def test_pick_free_port_avoids_reserved_ports():
    from armlab.cli import benchmark as bench_cli

    port = bench_cli._pick_free_port()
    assert 1 <= port <= 65535 and port not in (8000, 8765)


def test_attach_disconnect_writes_partial_report_and_exits_nonzero(tmp_path, monkeypatch, capsys):
    from armlab.cli import benchmark as bench_cli

    poll_n = [0]

    class DroppingClient:
        def __init__(self, port: int, **kwargs):
            self.port = port

        def get(self, path: str) -> dict:
            if path == "/api/config":
                return {"name": "jetson", "cameras": {}}
            if path == "/api/status":
                return {
                    "versions": {"agent": "0.1", "lerobot": "0.4.4"},
                    "camera": {"preview": "off"},
                    "host": {"cpu_agent_pct": 4.0, "cpu_total_pct": None, "temp_c": None},
                    "metrics": {},
                    "job": {"phase": None, "save_elapsed_s": None},
                }
            poll_n[0] += 1
            if poll_n[0] == 1:
                return {"generation": 0, "next_seq": 0, "dropped": 0, "samples": []}
            if poll_n[0] == 2:
                return {
                    "generation": 0,
                    "next_seq": 2,
                    "dropped": 0,
                    "rss_peak_mb": 95.0,
                    "samples": [
                        {
                            "seq": 1,
                            "t_s": 1.0,
                            "dt_ms": None,
                            "tick_ms": 0.5,
                            "period_ms": 16.667,
                            "state": "IDLE",
                            "phase": None,
                        },
                        {
                            "seq": 2,
                            "t_s": 1.016667,
                            "dt_ms": 16.667,
                            "tick_ms": 0.5,
                            "period_ms": 16.667,
                            "state": "IDLE",
                            "phase": None,
                        },
                    ],
                }
            raise OSError(f"connection lost to {tmp_path / 'secret' / 'panel-8000.key'}")

    monkeypatch.setattr(bench_cli, "_ViewerClient", DroppingClient)
    monkeypatch.setattr(bench_cli, "POLL_INTERVAL_S", 0.01)
    out = tmp_path / "partial.json"
    code = cli_main(
        ["benchmark", "--attach", "--port", "8000", "--duration", "5", "--out", str(out)]
    )
    capsys.readouterr()

    assert code == 1
    assert out.is_file()
    raw = out.read_text(encoding="utf-8")
    report = json.loads(raw)
    assert report["ok"] is False
    assert report["truncated"] is True
    assert report["summary"]["total_samples"] == 2
    assert str(tmp_path) not in raw and "panel-8000.key" not in raw
    assert any("OSError" in n for n in report["notes"])


def test_collect_disconnect_note_includes_http_status_without_body(tmp_path):
    import urllib.error

    from armlab.cli import benchmark as bench_cli

    poll_n = [0]

    class HttpErrClient:
        def get(self, path: str) -> dict:
            if path == "/api/config":
                return {"name": "jetson", "cameras": {}}
            if path == "/api/status":
                return {
                    "versions": {"agent": "0.1", "lerobot": None},
                    "camera": {"preview": "off"},
                    "host": {"cpu_agent_pct": None, "cpu_total_pct": None, "temp_c": None},
                    "metrics": {},
                }
            poll_n[0] += 1
            if poll_n[0] == 1:
                return {"generation": 0, "next_seq": 0, "dropped": 0, "samples": []}
            raise urllib.error.HTTPError(
                f"http://127.0.0.1:8000/api/benchmark/samples?path={tmp_path}",
                403,
                "Forbidden secret-body",
                {},
                None,
            )

    now = [0.0]
    report = bench_cli.collect(
        HttpErrClient(),
        duration_s=5.0,
        poll_s=1.0,
        simulation=False,
        clock=lambda: now[0],
        sleep=lambda dt: now.__setitem__(0, now[0] + dt),
    )
    assert report["ok"] is False and report["truncated"] is True
    note_text = " ".join(report["notes"])
    assert "HTTPError 403" in note_text
    assert "secret-body" not in note_text and str(tmp_path) not in note_text
