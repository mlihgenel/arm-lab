"""Stops and other commands that arrive at the same moment."""

from __future__ import annotations

import time

import pytest
from pydantic import ValidationError

from armlab.config import SafetyConfig
from armlab.protocol import Ack, ErrorMsg, State
from tests.test_worker import STRICT_SAFETY, C, Rig, _recording_rig


def _goal_writes(rig, mark):
    return [n for _, n in rig.calls[mark:] if n == "write_goal"]


def test_stop_that_cannot_hold_the_arm_locks_it_without_cutting_torque():
    r = Rig()
    try:
        r.cmd(C.CONNECT)
        r.cmd(C.TELEOP_START)
        assert r.wait_for(lambda s: s.job.phase == "follow", timeout=5)
        torque = r.follower.torque_on

        def bad_hold():
            raise ConnectionError("one bad status packet")

        r.follower.hold = bad_hold
        res = r.worker.request_stop("s").result(timeout=2)
        mark = len(r.calls)
        time.sleep(0.4)
        assert isinstance(res, ErrorMsg) and "could not be held" in res.message
        assert r.state == State.ESTOP  # locked, no goal is written any more
        assert not _goal_writes(r, mark)
        assert r.follower.torque_on == torque  # torque is not cut
    finally:
        r.close()


def test_stop_that_cannot_hold_ends_the_recording(tmp_path):
    r, _ = _recording_rig(tmp_path)
    try:

        def bad_hold():
            raise RuntimeError("hold failed")

        r.follower.hold = bad_hold
        res = r.worker.request_stop("s").result(timeout=2)
        time.sleep(0.4)
        snap = r.worker.snapshot()
        assert isinstance(res, ErrorMsg)
        assert snap.state == State.ESTOP
        assert r.worker._rec is None
    finally:
        r.close()


def test_a_working_stop_is_unchanged():
    r = Rig()
    try:
        r.cmd(C.CONNECT)
        r.cmd(C.TELEOP_START)
        assert r.wait_for(lambda s: s.job.phase == "follow", timeout=5)
        assert isinstance(r.worker.request_stop("s").result(timeout=2), Ack)
        assert r.wait_for(lambda s: s.state == State.IDLE, timeout=2)  # the reply may come first
    finally:
        r.close()


def test_estop_is_not_confirmed_when_nothing_reached_the_arm():
    r = Rig(safety=SafetyConfig(worker_tick_timeout_ms=5000, estop_mode="torque_off"))
    try:
        r.cmd(C.CONNECT)
        r.cmd(C.TELEOP_START)

        def dead(*_a, **_k):
            raise OSError(5, "Input/output error")

        r.follower.hold = dead
        r.follower.torque = dead
        res = r.worker.request_estop("e").result(timeout=2)
        assert isinstance(res, ErrorMsg)
        assert "could not be held" in res.message and "torque could not be cut" in res.message
        assert r.state == State.ESTOP  # the latch itself still happened
    finally:
        r.close()


def test_a_second_estop_press_retries_a_hold_that_failed():
    r = Rig()
    try:
        r.cmd(C.CONNECT)
        r.cmd(C.TELEOP_START)
        real = r.follower.hold
        fail = {"on": True}

        def flaky():
            if fail["on"]:
                raise OSError(5, "Input/output error")
            real()

        r.follower.hold = flaky
        assert isinstance(r.worker.request_estop("e").result(timeout=2), ErrorMsg)
        fail["on"] = False
        assert isinstance(r.worker.request_estop("e2").result(timeout=2), Ack)
    finally:
        r.close()


def test_a_slow_command_while_recording_is_a_control_gap_and_latches_estop(tmp_path):
    r, made = _recording_rig(tmp_path, safety=STRICT_SAFETY)
    try:
        orig = made[0].discard_episode

        def slow_discard():
            time.sleep(0.9)  # longer than worker_tick_timeout_ms
            orig()

        made[0].discard_episode = slow_discard
        r.cmd(C.RECORD_RERECORD)
        assert r.wait_for(lambda s: s.state == State.ESTOP, timeout=3)
    finally:
        r.close()


def test_a_slow_preview_change_in_teleop_latches_estop(monkeypatch):
    r = Rig(safety=STRICT_SAFETY)
    try:
        r.cmd(C.CONNECT)
        r.cmd(C.TELEOP_START)
        assert r.wait_for(lambda s: s.job.phase == "follow", timeout=5)
        configure = r.worker._preview_enc.configure

        def slow(**kw):
            time.sleep(0.9)
            configure(**kw)

        monkeypatch.setattr(r.worker._preview_enc, "configure", slow)
        r.cmd(C.PREVIEW_SET, fps=10)
        assert r.wait_for(lambda s: s.state == State.ESTOP, timeout=3)
    finally:
        r.close()


def test_a_slow_connect_in_idle_is_still_not_a_gap():
    r = Rig(safety=STRICT_SAFETY)
    try:
        connect = r.follower.connect

        def slow():
            time.sleep(0.9)
            connect()

        r.follower.connect = slow
        assert isinstance(r.cmd(C.CONNECT), Ack)
        time.sleep(0.3)
        assert r.state == State.IDLE
    finally:
        r.close()


def test_a_bus_error_while_a_recording_starts_leaves_no_open_session(tmp_path):
    from armlab.recording import mock_dataset_factory

    r = Rig(dataset_factory=mock_dataset_factory(), write_root=tmp_path / "ds")
    try:
        r.cmd(C.CONNECT)
        torque = r.follower.torque
        calls = {"n": 0}

        def flaky(on):
            calls["n"] += 1
            if calls["n"] == 1:
                raise ConnectionError("one bad status packet")
            torque(on)

        r.follower.torque = flaky
        args = {"task": "t", "episodes": 1, "episode_s": 5, "countdown_s": 0}
        assert isinstance(r.cmd(C.RECORD_START, dataset="demo", **args), ErrorMsg)
        time.sleep(0.3)
        assert r.worker._rec is None
        assert r.worker.snapshot().job.dataset is None
        assert not (tmp_path / "ds" / "demo").exists()
        assert isinstance(r.cmd(C.RECORD_START, dataset="demo2", **args), Ack)
    finally:
        r.close()


def test_connect_after_an_overtemp_trip_is_refused_and_torque_stays_off():
    r = Rig(faults={"overtemp"})
    try:
        r.cmd(C.CONNECT)
        assert r.wait_for(lambda s: s.state == State.ERROR, timeout=5)
        assert not r.follower.torque_on
        r.cmd(C.CONNECT)
        assert r.state == State.ERROR  # at once, not after a few health checks
        assert not r.follower.torque_on
        assert isinstance(r.cmd(C.TELEOP_START), ErrorMsg)
        assert r.worker.snapshot().failure_hint == "overtemp"
    finally:
        r.close()


def test_estop_reset_waits_until_the_arm_has_cooled():
    from armlab.hw.base import Health

    r = Rig()
    try:
        r.cmd(C.CONNECT)
        r.cmd(C.TELEOP_START)
        r.worker.request_estop("e").result(timeout=2)
        real = r.follower.read_health
        r.follower.read_health = lambda: Health(voltage_v=12.0, temperature_c={"elbow_flex": 80.0})
        res = r.cmd(C.ESTOP_RESET)
        assert isinstance(res, ErrorMsg) and "cannot unlock" in res.message
        assert r.state == State.ESTOP
        r.follower.read_health = real
        assert isinstance(r.cmd(C.ESTOP_RESET), Ack)
        assert r.state == State.IDLE
    finally:
        r.close()


def test_one_corrupted_temperature_reading_does_not_block_a_connect():
    from armlab.hw.base import Health

    r = Rig()
    try:
        real = r.follower.read_health
        calls = {"n": 0}

        def read():
            calls["n"] += 1
            return (
                Health(voltage_v=12.0, temperature_c={"elbow_flex": 83.0})
                if calls["n"] == 1
                else real()
            )

        r.follower.read_health = read
        assert isinstance(r.cmd(C.CONNECT), Ack)
        assert r.state == State.IDLE
    finally:
        r.close()


@pytest.mark.parametrize(
    "field, value",
    [
        ("approach_max_s", 0),
        ("rest_max_s", 0),
        ("approach_speed", 0),
        ("rest_speed", -1),
        ("worker_tick_timeout_ms", -1),
        ("worker_tick_timeout_ms", 1_000_000),
        ("joint_margin_deg", -30),
        ("confirm_readings", 0),
        ("client_ping_timeout_s", 0),
        ("max_temp_rate_c_per_s", 0),
    ],
)
def test_safety_values_that_would_weaken_or_break_the_loop_are_refused(field, value):
    with pytest.raises(ValidationError):
        SafetyConfig(**{field: value})


def test_the_default_and_example_safety_values_are_valid():
    SafetyConfig()


def test_a_nan_from_the_leader_never_becomes_a_goal():
    import math

    r = Rig()
    try:
        r.cmd(C.CONNECT)
        r.cmd(C.TELEOP_START)
        assert r.wait_for(lambda s: s.job.phase == "follow", timeout=5)
        held = dict(r.follower.goal)
        read = r.leader.read_positions
        r.leader.read_positions = lambda: {**read(), "elbow_flex": math.nan}
        assert r.wait_for(lambda s: s.state == State.ERROR, timeout=3)
        assert all(math.isfinite(v) for v in r.follower.goal.values())
        assert abs(r.follower.goal["elbow_flex"] - held["elbow_flex"]) < 5
    finally:
        r.close()


@pytest.mark.parametrize("bad", [float("inf"), float("nan")])
def test_non_finite_safety_values_are_refused(bad):
    for field in ("rest_speed", "approach_speed", "max_temp_rate_c_per_s"):
        with pytest.raises(ValidationError):
            SafetyConfig(**{field: bad})


def test_warn_thresholds_must_come_before_stop():
    from armlab.config import TempThresholds, VoltageThresholds

    with pytest.raises(ValidationError):
        TempThresholds(warn=70, stop=65)
    with pytest.raises(ValidationError):
        VoltageThresholds(warn=10.0, stop=11.0)


def test_clip_refuses_a_value_that_is_not_a_number():
    import math

    from armlab.motion import clip

    with pytest.raises(ValueError):
        clip({"elbow_flex": math.nan}, {"elbow_flex": (-80.0, 80.0)})


def test_a_rest_pose_with_a_nan_is_not_saved_and_not_loaded(tmp_path):
    import math

    from armlab.motion import load_rest

    path = tmp_path / "rest.yaml"
    path.write_text("positions: {elbow_flex: .nan}\n")
    assert load_rest(path) is None
    saved = tmp_path / "saved.yaml"
    r = Rig(rest_path=saved)
    try:
        r.cmd(C.CONNECT)
        pose = r.follower.read_positions()
        r.follower.read_positions = lambda: {**pose, "elbow_flex": math.nan}
        res = r.cmd(C.REST_SAVE)
        assert isinstance(res, ErrorMsg) and res.code == "busy" and "not a number" in res.message
        assert not saved.exists()
    finally:
        r.close()


def test_a_hot_arm_whose_torque_cannot_be_cut_says_so():
    from armlab.hw.base import Health

    r = Rig()
    try:
        r.follower.read_health = lambda: Health(voltage_v=12.0, temperature_c={"elbow_flex": 80.0})

        def dead(_on):
            raise OSError(5, "Input/output error")

        r.follower.torque = dead
        r.cmd(C.CONNECT)
        snap = r.worker.snapshot()
        assert snap.state == State.ERROR
        assert "cut the power" in (snap.message or "")
    finally:
        r.close()


def test_a_failed_unlock_hold_is_remembered_and_retried():
    r = Rig()
    try:
        r.cmd(C.CONNECT)
        r.cmd(C.TELEOP_START)
        r.worker.request_estop("e").result(timeout=2)
        real = r.follower.hold
        calls = []

        def flaky():
            calls.append(1)
            raise OSError(5, "Input/output error")

        r.follower.hold = flaky
        assert isinstance(r.cmd(C.ESTOP_RESET), ErrorMsg)
        assert r.state == State.ESTOP
        assert isinstance(r.worker.request_estop("e2").result(timeout=2), ErrorMsg)
        r.follower.hold = real
        assert isinstance(r.worker.request_estop("e3").result(timeout=2), Ack)
        r.follower.hold = flaky
        assert isinstance(r.worker.request_estop("e4").result(timeout=2), Ack)
        assert len(calls) == 2  # the confirmed hold is not repeated
    finally:
        r.close()


def test_two_different_health_problems_are_not_one_confirmation():
    from armlab.hw.base import Health

    r = Rig()
    try:
        r.cmd(C.CONNECT)
        readings = iter(
            [
                Health(voltage_v=12.0, temperature_c={"elbow_flex": 81.0}),
                Health(voltage_v=9.0, temperature_c={"elbow_flex": 28.0}),
            ]
        )
        r.follower.read_health = lambda: next(readings)
        assert r.worker._confirmed_stop_event() is None
    finally:
        r.close()


@pytest.mark.timing
def test_the_first_move_after_a_slow_idle_is_not_a_control_gap():
    r = Rig(safety=SafetyConfig(worker_tick_timeout_ms=150))
    try:
        r.cmd(C.CONNECT)
        time.sleep(0.2)  # idle ticks are slower than the control period
        assert isinstance(r.cmd(C.TELEOP_START), Ack)
        time.sleep(0.4)
        assert r.state == State.TELEOP
    finally:
        r.close()
