"""M3 motion: approach ramp, joint limits, rest pose, park, stop/estop during moves, exit park."""

from __future__ import annotations

import time

import pytest

from armlab.config import SafetyConfig
from armlab.hw.base import limits_from_ranges
from armlab.motion import (
    RestPose,
    clip,
    lerp,
    load_rest,
    move_duration,
    save_rest,
    smoothstep,
)
from armlab.protocol import Ack, CommandType, ErrorCode, ErrorMsg, State
from tests.test_worker import Rig

C = CommandType
FAST = SafetyConfig(approach_speed=200, approach_max_s=0.6, rest_speed=200, rest_max_s=0.6)


# ---------------------------------------------------------------- pure helpers


def test_smoothstep_endpoints_and_monotonic():
    assert smoothstep(-1) == 0 and smoothstep(0) == 0 and smoothstep(1) == 1 and smoothstep(2) == 1
    xs = [smoothstep(i / 20) for i in range(21)]
    assert xs == sorted(xs)
    assert smoothstep(0.05) < 0.05  # eases in: slower than linear at the start


def test_lerp_and_clip():
    a, b = {"x": 0.0, "y": 10.0}, {"x": 100.0, "y": -10.0}
    assert lerp(a, b, 0.5) == {"x": 50.0, "y": 0.0}
    out, hit = clip({"x": 120.0, "y": -5.0}, {"x": (-90.0, 90.0), "y": (-90.0, 90.0)})
    assert out == {"x": 90.0, "y": -5.0} and hit == ["x"]


def test_move_duration_bounds():
    assert move_duration({"x": 0.0}, {"x": 0.0}, 40, 3) == 0.5  # never instant
    assert move_duration({"x": 0.0}, {"x": 40.0}, 40, 3) == pytest.approx(1.0)
    assert move_duration({"x": -100.0}, {"x": 100.0}, 40, 3) == 3  # capped


def test_limits_from_real_calibration_ranges():
    # values from the Orin follower (my_follower.json), 3 degree margin
    lim = limits_from_ranges({"shoulder_lift": (958, 3310), "gripper": (1842, 3298)}, 3)
    lo, hi = lim["shoulder_lift"]
    # degrees: half range 1176 ticks = 103.4 deg, minus the 3 deg margin
    assert -100.5 < lo < -100.3 and 100.3 < hi < 100.5
    glo, ghi = lim["gripper"]
    assert 2.0 < glo < 2.7 and 97.3 < ghi < 98.0


def test_limits_are_in_degrees_for_wide_and_narrow_joints():
    lim = limits_from_ranges({"wrist_roll": (0, 4095), "shoulder_pan": (1997, 2097)}, 3)
    assert -177.1 < lim["wrist_roll"][0] < -176.9  # a full turn is not cut off near 97
    # narrow joint (+-4.4 deg): the margin applies, capped at a quarter of the range per side
    lo, hi = lim["shoulder_pan"]
    assert 2.1 < hi < 2.3 and lo == -hi


def test_rest_file_roundtrip(tmp_path):
    p = tmp_path / "dev.rest.yaml"
    assert load_rest(p) is None
    save_rest(p, RestPose({"a": 1.234567}, "sha1"))
    r = load_rest(p)
    assert r.positions == {"a": 1.23} and r.valid_for("sha1") and not r.valid_for("other")
    p.write_text("garbage: [")  # unreadable file must not crash the agent
    with pytest.raises(Exception):  # noqa: B017 - yaml error type is not part of our API
        load_rest(p)
    p.write_text("positions: 3\n")
    assert load_rest(p) is None


# ---------------------------------------------------------------- worker behaviour


@pytest.fixture
def rig(tmp_path):
    r = Rig(safety=FAST, rest_path=tmp_path / "mock.rest.yaml")
    yield r
    r.close()


def _dist(a: dict, b: dict) -> float:
    return max(abs(a[j] - b[j]) for j in a)


def test_teleop_starts_with_approach_without_jumping(rig):
    rig.cmd(C.CONNECT)
    start = rig.follower.read_positions()
    lead = rig.leader.read_positions()
    assert _dist(start, lead) > 20, "mock leader should start far from the follower"
    assert isinstance(rig.cmd(C.TELEOP_START), Ack)
    snap = rig.worker.snapshot()
    assert snap.state == State.TELEOP and snap.job.phase == "approach"
    # first goals stay near the start pose: no jump to the leader
    time.sleep(0.05)
    assert _dist(rig.follower.goal, start) < 15
    assert rig.wait_for(lambda s: s.job.phase == "follow", timeout=2)
    # FAST ramps faster than max_relative_target allows, so the follower may still be catching
    # up when "follow" begins; it must converge on the leader shortly after.
    end = time.monotonic() + 2.0
    while _dist(rig.follower.read_positions(), rig.leader.read_positions()) > 8:
        assert time.monotonic() < end, "follower never caught up with the leader"
        time.sleep(0.02)


def test_default_approach_stays_within_the_per_tick_limit(rig):
    """With the shipped speeds the ramp never needs more than max_relative_target per tick."""
    s = SafetyConfig()
    full = 200.0  # the longest possible joint travel
    dur = move_duration({"x": -100.0}, {"x": 100.0}, s.approach_speed, s.approach_max_s)
    peak_per_tick = 1.5 * full / dur / 60  # smoothstep peak velocity is 1.5x the average
    assert peak_per_tick < rig.device.robot.max_relative_target


def test_teleop_goals_respect_joint_limits(rig):
    rig.cmd(C.CONNECT)
    lim = rig.follower.joint_limits(3)
    rig.leader._leader_positions = lambda: {j: 150.0 for j in lim}  # leader "beyond" every limit
    rig.cmd(C.TELEOP_START)
    assert rig.wait_for(lambda s: s.job.phase == "follow", timeout=2)
    time.sleep(0.1)
    for j, (lo, hi) in lim.items():
        assert lo - 1e-6 <= rig.follower.goal[j] <= hi + 1e-6


def test_rest_go_requires_a_saved_pose(rig):
    rig.cmd(C.CONNECT)
    for cmd in (C.REST_GO, C.PARK):
        res = rig.cmd(cmd)
        assert isinstance(res, ErrorMsg) and res.code == ErrorCode.RANGE
    assert rig.worker.snapshot().rest.available is False


def test_rest_save_then_rest_go(rig, tmp_path):
    rig.cmd(C.CONNECT)
    assert isinstance(rig.cmd(C.REST_SAVE), Ack)
    saved = dict(rig.worker.snapshot().rest.positions)
    assert rig.worker.snapshot().rest.valid and (tmp_path / "mock.rest.yaml").is_file()

    rig.cmd(C.TELEOP_START)  # move away from the rest pose
    assert rig.wait_for(lambda s: s.job.phase == "follow", timeout=2)
    time.sleep(0.2)
    rig.worker.request_stop("s").result(timeout=2)
    assert _dist(rig.follower.read_positions(), saved) > 5

    assert isinstance(rig.cmd(C.REST_GO), Ack)
    assert rig.worker.snapshot().state == State.PARKING
    assert rig.wait_for(lambda s: s.state == State.IDLE, timeout=3)
    time.sleep(0.2)
    assert _dist(rig.follower.read_positions(), saved) < 3
    assert rig.follower.torque_on


def test_park_ends_disconnected_with_torque_off(rig):
    rig.cmd(C.CONNECT)
    rig.cmd(C.REST_SAVE)
    assert isinstance(rig.cmd(C.PARK), Ack)
    assert rig.wait_for(lambda s: s.state == State.DISCONNECTED, timeout=3)
    assert not rig.follower.connected and not rig.follower.torque_on
    assert rig.worker.snapshot().torque is None


def test_disconnect_with_park_flag(rig):
    rig.cmd(C.CONNECT)
    rig.cmd(C.REST_SAVE)
    assert isinstance(rig.cmd(C.DISCONNECT, park=True), Ack)
    assert rig.wait_for(lambda s: s.state == State.DISCONNECTED, timeout=3)


def test_stop_and_estop_interrupt_parking(tmp_path):
    slow = SafetyConfig(rest_speed=1, rest_max_s=4.0)
    for kind in ("stop", "estop"):
        r = Rig(safety=slow, rest_path=tmp_path / f"{kind}.rest.yaml")
        try:
            r.cmd(C.CONNECT)
            r.cmd(C.REST_SAVE)
            r.cmd(C.TELEOP_START)
            time.sleep(0.6)
            r.worker.request_stop("s").result(timeout=2)
            r.cmd(C.REST_GO)
            assert r.worker.snapshot().state == State.PARKING
            fut = r.worker.request_stop("x") if kind == "stop" else r.worker.request_estop("x")
            assert isinstance(fut.result(timeout=2), Ack)
            want = State.IDLE if kind == "stop" else State.ESTOP
            assert r.worker.snapshot().state == want
            assert r.worker.snapshot().job.phase is None
        finally:
            r.close()


def test_rest_save_clips_into_the_safe_range_and_warns(rig):
    """The folded rest pose sits at the mechanical limit; it is stored inside the safe range."""
    rig.cmd(C.CONNECT)
    rig.cmd(C.REST_SAVE)
    lim = rig.follower.joint_limits(3)
    snap = rig.worker.snapshot()
    for j, v in snap.rest.positions.items():
        lo, hi = lim[j]
        assert lo - 1e-6 <= v <= hi + 1e-6, j
    assert "clipped" in snap.message and "elbow_flex" in snap.message


def test_rest_pose_invalid_after_calibration_change(rig):
    rig.cmd(C.CONNECT)
    rig.cmd(C.REST_SAVE)
    rig.worker._rest.calibration_sha256 = "another-calibration"
    rig.worker._publish(force=True)
    snap = rig.worker.snapshot()
    assert snap.rest.available and not snap.rest.valid
    res = rig.cmd(C.REST_GO)
    assert isinstance(res, ErrorMsg) and "another calibration" in res.message


def test_rest_pose_survives_restart(tmp_path):
    path = tmp_path / "mock.rest.yaml"
    r = Rig(safety=FAST, rest_path=path)
    try:
        r.cmd(C.CONNECT)
        r.cmd(C.REST_SAVE)
    finally:
        r.close()
    r2 = Rig(safety=FAST, rest_path=path)
    try:
        r2.cmd(C.CONNECT)
        assert r2.worker.snapshot().rest.valid
    finally:
        r2.close()


def test_shutdown_parks_when_rest_pose_is_valid(tmp_path):
    r = Rig(safety=FAST, rest_path=tmp_path / "mock.rest.yaml")
    r.cmd(C.CONNECT)
    r.cmd(C.REST_SAVE)
    saved = dict(r.worker.snapshot().rest.positions)
    r.cmd(C.TELEOP_START)
    assert r.wait_for(lambda s: s.job.phase == "follow", timeout=2)
    time.sleep(0.3)
    r.close()  # like SIGTERM: worker parks, then disconnects
    assert not r.follower.connected
    assert _dist(r.follower.goal, saved) < 1


def test_shutdown_without_rest_pose_just_disconnects(rig):
    rig.cmd(C.CONNECT)
    rig.cmd(C.TELEOP_START)
    rig.close()
    assert not rig.follower.connected


def test_status_reports_torque(rig):
    assert rig.worker.snapshot().torque is None
    rig.cmd(C.CONNECT)
    assert rig.worker.snapshot().torque is True


def test_park_and_disconnect_refused_after_estop(rig):
    """Regression (Orin, 2026-12-10): ESTOP -> "park and disconnect" raised ESTOP -> PARKING and
    left the worker in ERROR, where the same choice failed again."""
    rig.cmd(C.CONNECT)
    assert isinstance(rig.cmd(C.REST_SAVE), Ack)
    rig.worker.request_estop("e1").result(timeout=2)
    before = rig.follower.read_positions()
    res = rig.cmd(C.DISCONNECT, park=True)
    assert isinstance(res, ErrorMsg) and res.code == ErrorCode.BUSY
    snap = rig.worker.snapshot()
    assert snap.state == State.ESTOP and snap.failure_hint is None
    assert rig.follower.read_positions() == before  # the arm was not moved
    assert isinstance(rig.cmd(C.DISCONNECT, park=False), Ack)
    assert rig.state == State.DISCONNECTED


def test_rest_save_creates_the_folder_and_survives_write_errors(tmp_path):
    r = Rig(safety=FAST, rest_path=tmp_path / "new" / "dir" / "dev.rest.yaml")
    try:
        r.cmd(C.CONNECT)
        assert isinstance(r.cmd(C.REST_SAVE), Ack)
        assert (tmp_path / "new" / "dir" / "dev.rest.yaml").is_file()
    finally:
        r.close()
    blocker = tmp_path / "file"
    blocker.write_text("")
    r = Rig(safety=FAST, rest_path=blocker / "dev.rest.yaml")  # parent is a file
    try:
        r.cmd(C.CONNECT)
        res = r.cmd(C.REST_SAVE)
        assert isinstance(res, ErrorMsg) and res.code == ErrorCode.INTERNAL
        assert r.state == State.IDLE and not r.worker.snapshot().rest.available
    finally:
        r.close()
