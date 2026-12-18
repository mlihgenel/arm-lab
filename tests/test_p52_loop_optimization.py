"""P5.2-A control-loop optimizations: staggered health reads and publish-paced follower reads."""

from __future__ import annotations

import pytest

from armlab.config import SafetyConfig, load_device
from armlab.hw.mock import MockArm, MockCamera
from armlab.paths import BUILTIN_DEVICES
from armlab.protocol import Command, CommandType, FailureHint, State
from armlab.recording import mock_dataset_factory
from armlab.worker import PUBLISH_MIN_INTERVAL_S, Worker


def _connected_worker(tmp_path, *, safety: SafetyConfig | None = None) -> Worker:
    cfg = load_device(BUILTIN_DEVICES / "mock.yaml")
    cfg.datasets.write_root = str(tmp_path / "datasets")
    leader = MockArm("leader", cfg.teleop)
    follower = MockArm("follower", cfg.robot, leader=leader)
    camera = MockCamera(next(iter(cfg.cameras.values())))
    worker = Worker(
        cfg,
        safety or SafetyConfig(worker_tick_timeout_ms=5000),
        follower,
        leader,
        camera,
        rest_path=tmp_path / "rest.json",
        dataset_factory=mock_dataset_factory(),
    )
    worker._do_connect()
    assert worker._state == State.IDLE
    return worker


def test_health_check_reads_one_arm_per_tick_at_half_interval(tmp_path):
    worker = _connected_worker(tmp_path)
    seen: list[str] = []
    real_f = worker.follower.read_health
    real_l = worker.leader.read_health

    def read_f():
        seen.append("follower")
        return real_f()

    def read_l():
        seen.append("leader")
        return real_l()

    worker.follower.read_health = read_f  # type: ignore[method-assign]
    worker.leader.read_health = read_l  # type: ignore[method-assign]

    interval = worker.device.loop.health_every_n / worker.device.loop.teleop_hz
    t0 = 500.0
    worker._next_health = t0

    seen.clear()
    worker._tick(t0)
    assert seen == ["follower"]
    assert worker._next_health == pytest.approx(t0 + interval / 2)

    seen.clear()
    worker._tick(t0 + interval / 2)
    assert seen == ["leader"]
    assert worker._next_health == pytest.approx(t0 + interval)

    seen.clear()
    worker._tick(t0 + interval)
    assert seen == ["follower"]


def test_staggered_health_keeps_warning_across_other_arms_check_and_still_trips_on_stop(tmp_path):
    safety = SafetyConfig(worker_tick_timeout_ms=5000, confirm_readings=2)
    worker = _connected_worker(tmp_path, safety=safety)
    step = (worker.device.loop.health_every_n / worker.device.loop.teleop_hz) / 2
    t = 500.0
    worker._next_health = t

    # Follower enters warning temperature; leader stays cool.
    worker.follower.temp_c = dict.fromkeys(worker.follower.temp_c, 66.0)
    worker._tick(t)  # follower reading 1 (not confirmed yet)
    t += step
    worker._tick(t)  # leader reading 1 (ok)
    t += step
    worker._tick(t)  # follower reading 2 -> warning confirmed
    assert worker._warning and "66" in worker._warning

    # Next tick checks leader (healthy): follower warning must NOT vanish.
    t += step
    worker._tick(t)  # leader reading 2 (ok)
    assert worker._warning and "66" in worker._warning
    assert worker._state == State.IDLE

    # Follower enters stop temperature -> trips after confirm_readings (2) follower checks.
    worker.follower.temp_c = dict.fromkeys(worker.follower.temp_c, 72.0)
    t += step
    worker._tick(t)  # follower stop reading 1
    assert worker._state == State.IDLE
    t += step
    worker._tick(t)  # leader ok
    assert worker._state == State.IDLE
    t += step
    worker._tick(t)  # follower stop reading 2 -> trip
    assert worker._state == State.ERROR
    assert worker._failure_hint == FailureHint.OVERTEMP


def test_health_check_defers_past_recording_observe_tick(tmp_path):
    worker = _connected_worker(tmp_path)
    res = worker._record_start(
        Command(
            type=CommandType.RECORD_START,
            args={
                "dataset": "bench_defer",
                "task": "test",
                "episodes": 1,
                "episode_s": 10.0,
                "countdown_s": 0,
            },
        )
    )
    assert worker._rec is not None, res
    # Jump straight into active recording phase (skipping approach ramp).
    worker._move = None
    worker._begin_episode(100.0)
    assert worker._state == State.RECORDING
    assert worker._rec is not None and worker._rec.every == 2

    events_per_tick: list[list[str]] = []
    real_obs = worker.follower.observe
    real_fh = worker.follower.read_health
    real_lh = worker.leader.read_health

    def spy_obs():
        events_per_tick[-1].append("observe")
        return real_obs()

    def spy_fh():
        events_per_tick[-1].append("health")
        return real_fh()

    def spy_lh():
        events_per_tick[-1].append("health")
        return real_lh()

    worker.follower.observe = spy_obs  # type: ignore[method-assign]
    worker.follower.read_health = spy_fh  # type: ignore[method-assign]
    worker.leader.read_health = spy_lh  # type: ignore[method-assign]

    # Schedule health check right on tick 1, which is an observe tick ((ticks-1) % 2 == 0).
    t = 100.016
    worker._next_health = t
    events_per_tick.append([])
    worker._tick(t)
    assert events_per_tick[-1] == ["observe"]  # health deferred, no collision!

    # Very next tick (non-observe) runs the deferred health check.
    t += 1 / 60
    events_per_tick.append([])
    worker._tick(t)
    assert events_per_tick[-1] == ["health"]


def test_teleop_skips_follower_position_read_on_non_publish_ticks(tmp_path, monkeypatch):
    worker = _connected_worker(tmp_path)
    worker._set_state(State.TELEOP)
    worker._phase = "follow"

    # Control perf_counter deterministically so publish fires at exact 50 ms cadence.
    clock = [1000.0]
    monkeypatch.setattr("armlab.worker.time.perf_counter", lambda: clock[0])
    worker._last_publish = clock[0]

    reads = [0]
    real_read = worker.follower.read_positions

    def count_read():
        reads[0] += 1
        return real_read()

    worker.follower.read_positions = count_read  # type: ignore[method-assign]
    # Seed initial joints so first tick doesn't read merely because joints are empty.
    worker._joints = {"follower": real_read(), "leader": worker.leader.read_positions()}
    reads[0] = 0

    # 6 ticks at ~59 Hz (0.017 s step -> 2 publish ticks at 0.051 s and 0.102 s).
    seq_before = worker._seq
    for _ in range(6):
        clock[0] += 0.017
        worker._tick(clock[0])

    publishes = worker._seq - seq_before
    assert publishes == 2
    assert reads[0] == publishes, f"expected follower read only on publish ticks, got {reads[0]}"
    assert worker.snapshot().joints["follower"]

    # In IDLE at 10 Hz (100 ms >= PUBLISH_MIN_INTERVAL_S), every tick reads follower positions.
    worker._set_state(State.IDLE)
    reads[0] = 0
    for _ in range(3):
        clock[0] += max(0.1, PUBLISH_MIN_INTERVAL_S * 2)
        worker._tick(clock[0])
    assert reads[0] == 3


def test_parking_settle_tick_reads_follower_positions_only_once(tmp_path):
    worker = _connected_worker(tmp_path)
    # Create a rest pose far from current follower position so settle does not finish immediately.
    current = worker.follower.read_positions()
    far_target = {k: (v + 30.0 if k == "shoulder_pan" else v) for k, v in current.items()}
    worker._rest_save(Command(type=CommandType.REST_SAVE))
    worker._rest.positions = far_target  # type: ignore[union-attr]
    worker._start_rest_move(Command(type=CommandType.REST_GO), then="idle")
    assert worker._state == State.PARKING and worker._move is not None

    reads = [0]
    real_read = worker.follower.read_positions

    def count_read():
        reads[0] += 1
        return real_read()

    worker.follower.read_positions = count_read  # type: ignore[method-assign]
    # Advance past ramp duration so _parking_step enters the settle position read.
    settle_t = worker._move.t0 + worker._move.duration + 0.01
    worker._last_publish = 0.0  # force publish on this tick too
    worker._next_health = settle_t + 10.0  # isolate position reads
    worker._tick(settle_t)
    assert reads[0] == 1
