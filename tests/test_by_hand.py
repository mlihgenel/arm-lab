"""The simulated arm is moved joint by joint from the panel (`sim_joints`): no leader arm needed."""

from __future__ import annotations

import math
import time

import pytest

from armlab.hw.base import JOINTS
from armlab.protocol import Ack, ErrorCode, ErrorMsg, State
from armlab.protocol import CommandType as C
from armlab.worker import BY_HAND_REST_S, BY_HAND_SPEED
from tests.test_sim_recording import SimRig
from tests.test_worker import Rig


@pytest.fixture
def rig():
    r = Rig()
    assert isinstance(r.cmd(C.CONNECT), Ack)
    yield r
    r.close()


@pytest.fixture
def sim(tmp_path):
    rigs = []

    def make(*extra):
        rigs.append(SimRig(tmp_path / "datasets", *extra))
        assert isinstance(rigs[-1].cmd(C.CONNECT), Ack)
        return rigs[-1]

    yield make
    for r in rigs:
        r.worker.shutdown()


def move(rig, **joints):
    return rig.cmd(C.SIM_JOINTS, joints=joints)


def refused(reply, code):
    return isinstance(reply, ErrorMsg) and reply.code is code


def still(rig, timeout=5.0):
    return rig.wait_for(lambda s: s.state is State.IDLE, timeout=timeout)


def test_a_joint_goes_where_it_is_asked_and_the_others_stay(rig):
    before = dict(rig.follower.goal)
    bent = before["elbow_flex"] - 20
    assert isinstance(move(rig, elbow_flex=bent), Ack)
    snap = rig.worker.snapshot()
    assert (snap.state, snap.job.phase) == (State.PARKING, "by_hand")
    assert still(rig)
    assert rig.follower.goal == pytest.approx({**before, "elbow_flex": bent})
    assert rig.worker.snapshot().torque


def test_a_new_place_is_followed_without_a_stop_in_between(rig):
    start = rig.follower.goal["shoulder_pan"]
    move(rig, shoulder_pan=start + 60)
    assert isinstance(move(rig, shoulder_pan=start - 10, gripper=70), Ack)
    assert rig.state is State.PARKING
    assert still(rig)
    assert rig.follower.goal["shoulder_pan"] == pytest.approx(start - 10)
    assert rig.follower.goal["gripper"] == pytest.approx(70)


def test_no_joint_is_faster_than_allowed(rig):
    sent, write = [], rig.follower.write_goal

    def note(goal):
        sent.append((time.perf_counter(), goal["shoulder_pan"]))
        return write(goal)

    rig.follower.write_goal = note
    start = rig.follower.goal["shoulder_pan"]
    move(rig, shoulder_pan=start + 45)
    assert still(rig)
    steps = [b[1] - a[1] for a, b in zip(sent, sent[1:], strict=False)]
    assert max(steps) <= BY_HAND_SPEED / rig.worker.device.loop.teleop_hz + 1e-6
    there = next(t for t, value in sent if value == pytest.approx(start + 45))
    assert there - sent[0][0] >= 45 / BY_HAND_SPEED * 0.8


def test_it_waits_a_moment_for_the_next_place_and_then_other_commands_work(rig):
    move(rig, gripper=rig.follower.goal["gripper"])
    began = time.monotonic()
    assert refused(rig.cmd(C.TELEOP_START), ErrorCode.BUSY)
    assert still(rig)
    assert time.monotonic() - began >= BY_HAND_REST_S * 0.8
    assert isinstance(rig.cmd(C.TELEOP_START), Ack)


def test_a_place_out_of_reach_ends_at_the_limit_that_the_panel_was_told(rig):
    low, high = rig.worker.snapshot().movable["wrist_flex"]
    move(rig, wrist_flex=high + 500)
    assert still(rig, timeout=8)
    assert rig.follower.goal["wrist_flex"] == pytest.approx(high)
    assert low < high


@pytest.mark.parametrize(
    "joints",
    [None, {}, [], {"nose": 1}, {"gripper": "10"}, {"gripper": True}, {"gripper": math.nan},
     {"gripper": 10, "elbow_flex": math.inf}],
)  # fmt: skip
def test_what_is_no_place_is_refused_and_moves_nothing(rig, joints):
    goal = dict(rig.follower.goal)
    assert refused(rig.cmd(C.SIM_JOINTS, joints=joints), ErrorCode.RANGE)
    assert rig.state is State.IDLE and rig.follower.goal == goal


def test_a_real_arm_is_never_moved_this_way(rig, monkeypatch):
    """Even one whose driver could tell its goal: what counts is the kind of the device."""
    goal = dict(rig.follower.goal)
    monkeypatch.setattr(rig.worker.device.robot, "type", "so101_follower")
    monkeypatch.setattr(rig.worker.device.teleop, "type", "so101_leader")
    assert refused(move(rig, gripper=50), ErrorCode.UNSUPPORTED)
    assert rig.state is State.IDLE and rig.follower.goal == goal
    assert rig.wait_for(lambda s: s.movable == {})


def test_the_panel_is_told_which_joints_only_while_connected(rig):
    assert set(rig.worker.snapshot().movable) == set(JOINTS)
    rig.cmd(C.DISCONNECT)
    assert rig.wait_for(lambda s: s.state is State.DISCONNECTED and s.movable == {})
    assert refused(move(rig, gripper=50), ErrorCode.BUSY)


def test_stop_holds_at_once_and_what_was_on_its_way_moves_nothing(rig):
    known = rig.worker.snapshot().stops
    move(rig, shoulder_pan=rig.follower.goal["shoulder_pan"] + 90)
    time.sleep(0.1)
    assert isinstance(rig.worker.request_stop("s").result(timeout=1), Ack)
    goal = dict(rig.follower.goal)
    assert rig.state is State.IDLE and rig.worker.snapshot().torque
    late = rig.cmd(C.SIM_JOINTS, joints={"shoulder_pan": 90}, stops=known)
    assert refused(late, ErrorCode.BUSY)
    time.sleep(0.15)
    assert rig.state is State.IDLE and rig.follower.goal == goal
    now = rig.worker.snapshot().stops
    assert isinstance(rig.cmd(C.SIM_JOINTS, joints={"gripper": 50}, stops=now), Ack)


def test_estop_locks(rig):
    move(rig, shoulder_pan=rig.follower.goal["shoulder_pan"] + 90)
    time.sleep(0.1)
    assert isinstance(rig.worker.request_estop("e").result(timeout=1), Ack)
    goal = dict(rig.follower.goal)
    assert rig.state is State.ESTOP
    assert refused(move(rig, shoulder_pan=0), ErrorCode.BUSY)
    time.sleep(0.15)
    assert rig.follower.goal == goal


def test_the_way_to_the_rest_pose_is_not_changed_by_hand(tmp_path):
    rig = Rig(rest_path=tmp_path / "rest.yaml")
    try:
        rig.cmd(C.CONNECT)
        rig.cmd(C.REST_SAVE)
        move(rig, shoulder_pan=rig.follower.goal["shoulder_pan"] + 40)
        assert still(rig)
        assert isinstance(rig.cmd(C.REST_GO), Ack)
        assert rig.worker.snapshot().job.phase == "parking"
        assert refused(move(rig, gripper=99), ErrorCode.BUSY)
    finally:
        rig.close()


def test_teleop_is_not_disturbed(rig):
    rig.cmd(C.TELEOP_START)
    assert refused(move(rig, gripper=99), ErrorCode.BUSY)
    assert rig.state is State.TELEOP


def test_what_the_gripper_holds_is_not_let_go_when_another_joint_moves(rig):
    """It is asked to close further than what it holds lets it. That goal must stay."""
    rig.follower.read_positions = lambda: {**rig.follower.goal, "gripper": 40.0}
    move(rig, gripper=10)
    assert still(rig)
    move(rig, shoulder_pan=rig.follower.goal["shoulder_pan"] + 5)
    assert still(rig)
    assert rig.follower.goal["gripper"] == pytest.approx(10)


def test_a_limp_arm_starts_from_where_it_is(rig):
    """An old goal says nothing about an arm that fell. It is held before its motors switch on."""
    rig.worker._torque = False
    rig.follower._pos = {**rig.follower._positions(), "elbow_flex": 12.0}
    rig.follower.read_positions = lambda: dict(rig.follower._pos)
    rig.follower.goal["elbow_flex"] = 80.0
    rig.follower._advance = lambda: None
    rig.calls.clear()
    assert isinstance(move(rig, gripper=50), Ack)
    order = [name for _, name in rig.calls if name in ("hold", "torque")]
    assert order == ["hold", "torque"] and rig.follower.goal["elbow_flex"] == 12.0


def test_the_simulated_arm_starts_from_where_it_is_when_it_connects(sim):
    rig = sim("--init-pan", "0.5")
    pan = math.degrees(0.5)
    assert rig.arm.goal_positions()["shoulder_pan"] == pytest.approx(pan, abs=0.5)
    assert isinstance(move(rig, gripper=60), Ack)
    rig.until(lambda s: s.state is State.IDLE)
    assert rig.arm.goal_positions()["shoulder_pan"] == pytest.approx(pan, abs=0.5)
    assert rig.arm.goal_positions()["gripper"] == pytest.approx(60, abs=0.5)
    rig.until(lambda s: abs(s.joints["follower"]["gripper"] - 60) < 2)


def test_a_simulation_that_is_lost_ends_it(sim):
    rig = sim()
    move(rig, shoulder_pan=90)
    rig.arm._proc.kill()
    rig.until(lambda s: s.state is State.ERROR)
    assert rig.snap().movable == {}
