"""Deterministic benchmark statistics, report schema, and comparison (P5.1 Part B)."""

from __future__ import annotations

import json

import pytest

from armlab import benchmark
from armlab.benchmark import TickSample


def test_percentile_first_covers_at_least_q_of_sorted_samples():
    assert benchmark.percentile_first([], 0.99) is None
    assert benchmark.percentile_first([4.2], 0.99) == 4.2
    # 100 samples 1..100: 99th value (99.0) covers 99/100 = 99%.
    assert benchmark.percentile_first(list(reversed(range(1, 101))), 0.99) == 99.0
    # 101 samples 1..101: ceil(0.99 * 101) = 100 -> 100th value (100.0) covers 100/101 >= 99%.
    assert benchmark.percentile_first(list(range(1, 102)), 0.99) == 100.0
    assert benchmark.percentile_first([10.0, 20.0, 30.0, 40.0], 0.5) == 20.0


def test_summarize_uses_monotonic_t_s_not_dt_ms_and_is_reproducible():
    # dt_ms is deliberately bogus (999.0) to prove intervals come from consecutive t_s.
    period_ms = 20.0  # 50 Hz
    t = 100.0
    samples: list[TickSample] = []
    # 1 leading transition tick + 100 steady intervals: 98 exact (20 ms), 22 ms, 26 ms.
    steps_ms = [20.0] + [20.0] * 98 + [22.0, 26.0]
    samples.append(TickSample(1, t, None, 1.0, period_ms, "TELEOP", "follow"))
    for i, step in enumerate(steps_ms, start=2):
        t += step / 1000.0
        samples.append(TickSample(i, t, 999.0, 1.0 + (i % 3) * 0.5, period_ms, "TELEOP", "follow"))

    host = [
        {
            "cpu_agent_pct": 12.0,
            "cpu_total_pct": None,
            "temp_c": None,
            "rss_peak_mb": 120.5,
            "worker_tick_p99_ms": 2.4,
            "worker_tick_jitter_p99_ms": 1.8,
            "worker_max_tick_late_ms": 6.0,
        },
        {
            "cpu_agent_pct": 14.0,
            "cpu_total_pct": None,
            "temp_c": None,
            "rss_peak_mb": 125.0,
            "worker_tick_p99_ms": 2.6,
            "worker_tick_jitter_p99_ms": 2.1,
            "worker_max_tick_late_ms": 6.0,
        },
    ]

    first = benchmark.summarize_samples(samples, dropped=0, host_samples=host, save_s=[1.2, 1.5])
    second = benchmark.summarize_samples(samples, dropped=0, host_samples=host, save_s=[1.2, 1.5])
    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)

    teleop = first["phases"]["teleop"]
    assert teleop["sample_count"] == 102
    assert teleop["interval_count"] == 100
    assert teleop["target_hz"] == 50.0
    assert teleop["mixed_period"] is False
    # 100 steady ticks over 2.008 s -> 49.80 Hz
    assert teleop["mean_hz"] == round(100 / 2.008, 2)
    # 100 jitter values: 98 zeros, one 2.0 ms, one 6.0 ms -> 99th value is 2.0 ms.
    assert teleop["jitter_p99_ms"] == 2.0
    assert teleop["jitter_max_ms"] == 6.0
    assert teleop["tick_p99_ms"] == 2.0

    # Unmeasured hardware/network fields stay null; worker legacy metrics are kept separate.
    assert first["host"]["temp_c_max"] is None
    assert first["host"]["cpu_total_pct"] is None
    assert first["host"]["cpu_agent_pct"] == 13.0
    assert first["host"]["peak_rss_mb"] == 125.0
    assert first["worker_metrics"]["tick_p99_ms"] == 2.6
    assert first["worker_metrics"]["max_tick_late_ms"] == 6.0
    assert first["network"]["tunnel_bytes_per_s"] is None
    assert first["cameras"]["drop_by_camera"] is None
    assert first["save_s"] == {"count": 2, "p50": 1.2, "p99": 1.5, "max": 1.5}


def test_summarize_handles_multiple_phases_and_mixed_period():
    samples = [
        # teleop at 60 Hz (16.667 ms)
        TickSample(1, 0.0, None, 0.5, 16.667, "TELEOP", "follow"),
        TickSample(2, 0.016667, 16.667, 0.6, 16.667, "TELEOP", "follow"),
        # recording at 30 Hz (33.333 ms)
        TickSample(3, 0.050, 33.333, 0.9, 33.333, "RECORDING", "recording"),
        TickSample(4, 0.083333, 33.333, 1.0, 33.333, "RECORDING", "recording"),
        # idle with genuinely mixed steady periods (20 ms then 50 ms after transition tick)
        TickSample(5, 0.103333, 20.0, 0.2, 20.0, "IDLE", None),
        TickSample(6, 0.123333, 20.0, 0.2, 20.0, "IDLE", None),
        TickSample(7, 0.173333, 50.0, 0.2, 50.0, "IDLE", None),
    ]
    out = benchmark.summarize_samples(samples, dropped=0)
    assert out["phases"]["teleop"]["target_hz"] == 60.0
    assert out["phases"]["teleop"]["mixed_period"] is False
    assert out["phases"]["recording"]["target_hz"] == 30.0
    assert out["phases"]["recording"]["mixed_period"] is False
    assert out["phases"]["idle"]["mixed_period"] is True
    assert out["phases"]["idle"]["target_hz"] is None
    assert out["phases"]["idle"]["periods_ms"] == [20.0, 50.0]


def test_summarize_skips_dropped_seq_gaps_and_handles_empty_or_truncated():
    # seq jumps from 3 to 10 (6 samples dropped): the huge t_s gap must NOT corrupt jitter.
    samples = [
        TickSample(1, 1.000, None, 0.5, 20.0, "IDLE", None),
        TickSample(2, 1.020, 20.0, 0.5, 20.0, "IDLE", None),
        TickSample(3, 1.040, 20.0, 0.5, 20.0, "IDLE", None),
        TickSample(10, 5.000, 20.0, 0.5, 20.0, "IDLE", None),
        TickSample(11, 5.020, 20.0, 0.5, 20.0, "IDLE", None),
        TickSample(12, 5.041, 21.0, 0.5, 20.0, "IDLE", None),
    ]
    out = benchmark.summarize_samples(samples, dropped=6)
    idle = out["phases"]["idle"]
    assert out["dropped_samples"] == 6
    assert idle["sample_count"] == 6
    assert idle["interval_count"] == 2  # steady intervals (2->3) and (11->12)
    assert idle["jitter_max_ms"] == 1.0

    empty = benchmark.summarize_samples([], dropped=0)
    assert empty["phases"] == {} and empty["total_samples"] == 0

    report = benchmark.build_report(
        meta={"device": "mock", "cameras": {}, "preview": "off", "agent_version": "0.1"},
        summary=out,
        simulation=True,
        ok=False,
        truncated=True,
        notes=["stopped by user"],
    )
    assert report["simulation"] is True
    assert report["ok"] is False and report["truncated"] is True
    assert report["notes"] == ["stopped by user"]


def test_compare_reports_computes_deltas_and_rejects_mismatched_conditions():
    meta = {
        "device": "mock",
        "cameras": {"front": "640x480@30"},
        "preview": "low",
        "agent_version": "0.1",
    }
    base_samples = [
        TickSample(1, 0.000, None, 2.0, 20.0, "TELEOP", "follow"),
        TickSample(2, 0.022, 22.0, 2.0, 20.0, "TELEOP", "follow"),
        TickSample(3, 0.044, 22.0, 2.0, 20.0, "TELEOP", "follow"),
    ]
    cand_samples = [
        TickSample(1, 0.000, None, 1.0, 20.0, "TELEOP", "follow"),
        TickSample(2, 0.020, 20.0, 1.0, 20.0, "TELEOP", "follow"),
        TickSample(3, 0.040, 20.0, 1.0, 20.0, "TELEOP", "follow"),
    ]
    r_base = benchmark.build_report(
        meta=meta,
        summary=benchmark.summarize_samples(base_samples, dropped=0),
        simulation=True,
    )
    r_cand = benchmark.build_report(
        meta={**meta, "agent_version": "0.2"},
        summary=benchmark.summarize_samples(cand_samples, dropped=0),
        simulation=True,
        truncated=True,
    )
    diff = benchmark.compare_reports(r_base, r_cand)
    teleop = diff["phases"]["teleop"]
    assert teleop["jitter_p99_ms"] == {"baseline": 2.0, "candidate": 0.0, "delta": -2.0}
    assert teleop["tick_p99_ms"] == {"baseline": 2.0, "candidate": 1.0, "delta": -1.0}
    assert any("truncated" in w for w in diff["warnings"])

    # Mismatched preview or simulation flag must be refused.
    r_other = benchmark.build_report(
        meta={**meta, "preview": "normal"},
        summary=benchmark.summarize_samples(cand_samples, dropped=0),
        simulation=True,
    )
    with pytest.raises(ValueError, match="preview"):
        benchmark.compare_reports(r_base, r_other)

    r_real = benchmark.build_report(
        meta=meta,
        summary=benchmark.summarize_samples(cand_samples, dropped=0),
        simulation=False,
    )
    with pytest.raises(ValueError, match="simulation"):
        benchmark.compare_reports(r_base, r_real)


def test_disconnected_is_separate_phase_from_idle():
    samples = [
        # DISCONNECTED at 10 Hz (100 ms)
        TickSample(1, 0.000, None, 0.2, 100.0, "DISCONNECTED", None),
        TickSample(2, 0.100, 100.0, 0.2, 100.0, "DISCONNECTED", None),
        TickSample(3, 0.200, 100.0, 0.2, 100.0, "DISCONNECTED", None),
        # Connected IDLE at 60 Hz (16.667 ms)
        TickSample(4, 0.250, 50.0, 0.3, 16.667, "IDLE", None),
        TickSample(5, 0.266667, 16.667, 0.3, 16.667, "IDLE", None),
        TickSample(6, 0.283334, 16.667, 0.3, 16.667, "IDLE", None),
    ]
    out = benchmark.summarize_samples(samples, dropped=0)
    assert "disconnected" in out["phases"] and "idle" in out["phases"]
    assert out["phases"]["disconnected"]["target_hz"] == 10.0
    assert out["phases"]["disconnected"]["mixed_period"] is False
    assert out["phases"]["disconnected"]["jitter_p99_ms"] == 0.0
    assert out["phases"]["idle"]["target_hz"] == 60.0
    assert out["phases"]["idle"]["mixed_period"] is False
    assert out["phases"]["idle"]["jitter_p99_ms"] == 0.0


def test_save_durations_derived_from_contiguous_saving_samples():
    samples = [
        TickSample(1, 0.0, None, 0.5, 33.333, "RECORDING", "recording"),
        # First save: 0.4 s span (1.0 -> 1.4)
        TickSample(2, 1.0, 1000.0, 0.5, 16.667, "SAVING", "saving"),
        TickSample(3, 1.2, 200.0, 0.5, 16.667, "SAVING", "saving"),
        TickSample(4, 1.4, 200.0, 0.5, 16.667, "SAVING", "saving"),
        TickSample(5, 2.0, 600.0, 0.5, 33.333, "RECORDING", "recording"),
        # Second save: 0.8 s span (3.0 -> 3.8)
        TickSample(6, 3.0, 1000.0, 0.5, 16.667, "SAVING", "saving"),
        TickSample(7, 3.8, 800.0, 0.5, 16.667, "SAVING", "saving"),
        TickSample(8, 4.0, 200.0, 0.5, 16.667, "IDLE", None),
    ]
    out = benchmark.summarize_samples(samples, dropped=0)
    assert out["save_s"] == {"count": 2, "p50": 0.4, "p99": 0.8, "max": 0.8}


def test_first_sample_of_each_phase_run_is_excluded_from_period_and_jitter():
    samples = [
        # DISCONNECTED at 10 Hz (100 ms)
        TickSample(1, 0.000, None, 0.2, 100.0, "DISCONNECTED", None),
        TickSample(2, 0.100, 100.0, 0.2, 100.0, "DISCONNECTED", None),
        TickSample(3, 0.200, 100.0, 0.2, 100.0, "DISCONNECTED", None),
        # First IDLE tick still carries the previous 100 ms period_ms and transition gap
        TickSample(4, 0.300, 100.0, 0.4, 100.0, "IDLE", None),
        # Steady IDLE ticks at 60 Hz (16.667 ms)
        TickSample(5, 0.316667, 16.667, 0.3, 16.667, "IDLE", None),
        TickSample(6, 0.333334, 16.667, 0.3, 16.667, "IDLE", None),
        TickSample(7, 0.350001, 16.667, 0.3, 16.667, "IDLE", None),
    ]
    out = benchmark.summarize_samples(samples, dropped=0)
    idle = out["phases"]["idle"]
    assert idle["sample_count"] == 4
    assert idle["interval_count"] == 2
    assert idle["mixed_period"] is False
    assert idle["target_hz"] == 60.0
    assert idle["periods_ms"] == [16.667]
    assert idle["jitter_p99_ms"] == 0.0
    assert idle["mean_hz"] == 60.0
