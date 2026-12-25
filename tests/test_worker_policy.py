"""A trained model drives the mock arm: how it starts, and everything that stops it."""

from __future__ import annotations

import math
import time

import numpy as np
import pytest

from armlab.config import SafetyConfig
from armlab.hw.base import JOINTS
from armlab.policy import Plan, PolicyClient, PolicyStatus, RunnableModel, fake_command
from armlab.protocol import Ack, Command, CommandType, ErrorCode, ErrorMsg, State
from tests.test_worker import Rig

C = CommandType
START = {
    "shoulder_pan": 15.0,
    "shoulder_lift": -80.0,
    "elbow_flex": 80.0,
    "wrist_flex": 10.0,
    "wrist_roll": 0.0,
    "gripper": 14.0,
}


class ScriptedModel:
    """Answers at once with a plan that turns the base to ``pan``, unless told otherwise."""

    def __init__(self, pan=25.0, rows=100):
        self.pan, self.rows = pan, rows
        self.silent = False
        self.state = PolicyStatus("ready", None, "test", {"front": (480, 640)})
        self.asked: list[float] = []
        self.forgotten = 0
        self.closed = False
        self._plan = None

    @property
    def waiting(self):
        return False

    def ask(self, observation, at):
        assert observation["front"].ndim == 3
        self.asked.append(at)
        if not self.silent:
            row = [self.pan if j == "shoulder_pan" else START[j] for j in JOINTS]
            self._plan = Plan(at, np.tile(np.array(row, dtype=float), (self.rows, 1)))
        return True

    def take(self):
        plan, self._plan = self._plan, None
        return plan

    def forget(self):
        self.forgotten += 1
        self._plan = None

    def status(self, now):
        return self.state

    def close(self):
        self.closed = True


@pytest.fixture
def rig():
    r = Rig()
    r.worker.set_clients(1)
    r.cmd(C.CONNECT)
    yield r
    r.close()


def load(rig, client=None, **changes):
    client = client or ScriptedModel()
    values = dict(id="0123456789ab", name="me/model", fps=30.0, start=START, client=client)
    rig.worker.set_model(RunnableModel(**{**values, "calibration": None, **changes}))
    assert rig.wait_for(lambda s: s.policy.model == "0123456789ab")
    return client


def go_to_start(rig):
    assert isinstance(rig.cmd(C.POLICY_HOME, model="0123456789ab"), Ack)
    assert rig.state is State.PARKING
    assert rig.wait_for(lambda s: s.state is State.IDLE and s.policy.at_start, timeout=8)


def begin(rig, **args):
    values = {"model": "0123456789ab", "seconds": 20, "look_every_s": 2.8}
    return rig.cmd(C.POLICY_START, **{**values, **args})


def running(rig):
    go_to_start(rig)
    assert isinstance(begin(rig), Ack)
    assert rig.wait_for(lambda s: s.job.phase == "running")


# ------------------------------------------------------------------ start


def test_nothing_moves_before_a_model_is_loaded(rig):
    for command in (C.POLICY_HOME, C.POLICY_START):
        reply = rig.cmd(command, model="0123456789ab", seconds=5, look_every_s=2.8)
        assert isinstance(reply, ErrorMsg) and reply.code is ErrorCode.BUSY
    assert rig.state is State.IDLE and rig.worker.snapshot().policy.state == "none"


def test_loading_a_model_leaves_the_arm_alone(rig):
    before = dict(rig.follower.goal)
    client = load(rig, ScriptedModel())
    client.state = PolicyStatus("loading")
    assert rig.wait_for(lambda s: s.policy.state == "loading")
    assert isinstance(begin(rig), ErrorMsg)
    assert rig.follower.goal == before and rig.state is State.IDLE


def test_it_goes_to_the_start_of_the_recordings_and_waits(rig):
    load(rig)
    assert rig.worker.snapshot().policy.start_problem == "not_at_start"
    assert isinstance(begin(rig), ErrorMsg)
    go_to_start(rig)
    snap = rig.worker.snapshot()
    assert snap.joints["follower"]["shoulder_pan"] == pytest.approx(15, abs=2)
    assert snap.policy.start_problem is None and snap.torque


def test_a_run_follows_the_model_and_ends_in_place(rig):
    client = load(rig)
    go_to_start(rig)
    assert isinstance(begin(rig, seconds=1), Ack)
    assert rig.state is State.POLICY
    assert rig.wait_for(lambda s: s.state is State.IDLE, timeout=4)
    snap = rig.worker.snapshot()
    assert rig.follower.goal["shoulder_pan"] == pytest.approx(25, abs=1)
    assert snap.torque and snap.policy.attempt_end == "time" and snap.policy.attempt
    assert snap.policy.attempt_s == pytest.approx(1, abs=0.3)
    assert client.forgotten


TRIAL = "0123456789ab/7"


def test_a_run_says_for_which_try_of_a_round_it_was(rig):
    load(rig)
    go_to_start(rig)
    assert isinstance(begin(rig, seconds=1, trial=TRIAL), Ack)
    assert rig.wait_for(lambda s: s.policy.attempt is not None, timeout=4)
    assert rig.worker.snapshot().policy.attempt_trial == TRIAL
    go_to_start(rig)
    assert isinstance(begin(rig, seconds=1), Ack)
    assert rig.wait_for(lambda s: s.policy.attempt is not None, timeout=4)
    assert rig.worker.snapshot().policy.attempt_trial is None


@pytest.mark.parametrize(
    "trial", ["", "abc", "0123456789ab/", "0123456789ab/12345", 7, TRIAL + " "]
)
def test_a_wrong_name_of_a_try_starts_nothing(rig, trial):
    load(rig)
    go_to_start(rig)
    reply = begin(rig, trial=trial)
    assert isinstance(reply, ErrorMsg) and reply.code is ErrorCode.RANGE
    assert rig.state is State.IDLE


def test_a_real_arm_cannot_be_started_with_the_place_of_a_simulated_object(rig):
    load(rig)
    go_to_start(rig)
    reply = begin(rig, trial=TRIAL, seed=5)
    assert isinstance(reply, ErrorMsg) and rig.state is State.IDLE


def test_a_stop_from_anywhere_is_counted_and_holds_back_what_was_on_its_way(rig):
    """Run all of one tab: a Stop of another tab must not be followed by its next command."""
    load(rig)
    seen = rig.worker.snapshot().stops
    assert isinstance(rig.cmd(C.POLICY_HOME, model="0123456789ab", stops=seen), Ack)
    rig.worker.request_stop("other tab").result(timeout=1)
    assert rig.worker.snapshot().stops == seen + 1 and rig.state is State.IDLE
    late = rig.cmd(C.POLICY_HOME, model="0123456789ab", stops=seen)
    assert isinstance(late, ErrorMsg) and late.code is ErrorCode.BUSY and rig.state is State.IDLE
    go_to_start(rig)
    assert isinstance(begin(rig, stops=seen), ErrorMsg) and rig.state is State.IDLE
    assert isinstance(begin(rig, stops=seen + 1), Ack)
    rig.worker.request_estop("e").result(timeout=1)
    assert rig.worker.snapshot().stops == seen + 2


def test_the_model_looks_again_as_often_as_asked(rig):
    client = load(rig)
    go_to_start(rig)
    begin(rig, seconds=2, look_every_s=0.5)
    assert rig.wait_for(lambda s: s.state is State.IDLE, timeout=5)
    gaps = np.diff(client.asked)
    assert len(gaps) >= 2 and gaps.min() > 0.45 and gaps.max() < 0.8


def test_a_goal_far_away_is_reached_no_faster_than_allowed():
    rig = Rig(safety=SafetyConfig(worker_tick_timeout_ms=5000, policy_max_speed=20))
    try:
        rig.worker.set_clients(1)
        rig.cmd(C.CONNECT)
        load(rig, ScriptedModel(pan=80.0))
        go_to_start(rig)
        begin(rig, seconds=1)
        assert rig.wait_for(lambda s: s.state is State.IDLE, timeout=4)
        assert 25 < rig.follower.goal["shoulder_pan"] < 40  # 15 + about 20 in one second
    finally:
        rig.close()


@pytest.mark.parametrize(
    "bad",
    [
        {"model": "ffffffffffff"},
        {"seconds": 0},
        {"seconds": 301},
        {"seconds": True},
        {"seconds": math.nan},
        {"look_every_s": 0.1},
        {"look_every_s": "2"},
    ],
)
def test_a_start_with_odd_values_is_refused(rig, bad):
    load(rig)
    go_to_start(rig)
    assert isinstance(begin(rig, **bad), ErrorMsg)
    assert rig.state is State.IDLE


def test_another_calibration_than_in_the_recordings_is_refused(rig):
    load(rig, calibration="f" * 64)
    assert rig.wait_for(lambda s: s.policy.start_problem == "calibration")
    assert isinstance(rig.cmd(C.POLICY_HOME, model="0123456789ab"), ErrorMsg)
    assert rig.state is State.IDLE


def test_it_does_not_start_when_nobody_watches(rig):
    load(rig)
    go_to_start(rig)
    rig.worker.set_clients(0)
    assert isinstance(begin(rig), ErrorMsg)
    assert rig.state is State.IDLE


# ------------------------------------------------------------------ what stops it


def held(rig):
    """The goal does not change any more."""
    goal = dict(rig.follower.goal)
    time.sleep(0.2)
    return rig.follower.goal == goal


def test_stop_holds_at_once_with_the_motors_on(rig):
    load(rig, ScriptedModel(pan=80.0))
    running(rig)
    assert isinstance(rig.worker.request_stop("s").result(timeout=1), Ack)
    assert rig.state is State.IDLE and held(rig)
    snap = rig.worker.snapshot()
    assert snap.torque and snap.policy.attempt_end == "stop"


def test_estop_locks_and_a_late_plan_changes_nothing(rig):
    client = load(rig, ScriptedModel(pan=80.0))
    running(rig)
    assert isinstance(rig.worker.request_estop("e").result(timeout=1), Ack)
    client._plan = Plan(time.perf_counter(), np.zeros((100, 6)))
    assert rig.state is State.ESTOP and held(rig)
    assert rig.worker.snapshot().policy.attempt_end == "estop"
    assert isinstance(begin(rig), ErrorMsg)


def test_the_arm_stops_as_soon_as_nobody_watches(rig):
    load(rig, ScriptedModel(pan=80.0))
    running(rig)
    rig.worker.set_clients(0)
    rig.worker.client_gone()
    assert rig.wait_for(lambda s: s.state is State.IDLE, timeout=0.5) and held(rig)
    assert "panel" in rig.worker.snapshot().policy.message


def test_it_also_stops_when_another_tab_takes_over_at_once(rig):
    load(rig)
    running(rig)
    rig.worker.client_gone()  # and set_clients(1) again before the next tick
    assert rig.wait_for(lambda s: s.state is State.IDLE, timeout=0.5)


def test_a_model_that_goes_silent_stops_the_arm_when_its_plan_ends(rig):
    client = load(rig, ScriptedModel(rows=16))  # half a second
    running(rig)
    client.silent = True
    assert rig.wait_for(lambda s: s.state is State.IDLE, timeout=3) and held(rig)
    snap = rig.worker.snapshot()
    assert snap.policy.attempt_end == "problem" and "model" in snap.policy.message


def test_a_model_that_fails_stops_the_arm_at_once(rig):
    client = load(rig, ScriptedModel(pan=80.0))
    running(rig)
    client.state = PolicyStatus("failed", "the model process ended (code 3)")
    assert rig.wait_for(lambda s: s.state is State.IDLE, timeout=0.5) and held(rig)
    assert "code 3" in rig.worker.snapshot().policy.message


def test_a_camera_that_goes_silent_stops_the_arm(rig, monkeypatch):
    load(rig, ScriptedModel(rows=16))
    running(rig)

    def no_frame():
        raise TimeoutError("camera 'front': frame is 900 ms old")

    monkeypatch.setattr(rig.follower, "observe", no_frame)
    assert rig.wait_for(lambda s: s.state is State.IDLE, timeout=3)
    assert "camera" in rig.worker.snapshot().policy.message


def test_overheating_stops_the_arm_like_in_teleop(rig):
    load(rig, ScriptedModel(pan=80.0))
    running(rig)
    rig.follower.temp_c = {j: 80.0 for j in JOINTS}
    assert rig.wait_for(lambda s: s.state is State.ERROR, timeout=6)
    assert rig.worker.snapshot().policy.attempt_end == "problem"


def test_a_failed_hold_locks_the_panel(rig, monkeypatch):
    load(rig, ScriptedModel(pan=80.0))
    running(rig)
    monkeypatch.setattr(rig.follower, "hold", lambda: (_ for _ in ()).throw(OSError("bus")))
    assert isinstance(rig.worker.request_stop("s").result(timeout=1), ErrorMsg)
    assert rig.state is State.ESTOP


# ------------------------------------------------------------------ the model itself


def test_a_model_is_not_changed_while_it_drives_the_arm(rig):
    load(rig)
    running(rig)
    assert rig.worker.policy_running()
    with pytest.raises(RuntimeError, match="[Ss]top"):
        rig.worker.set_model(None)
    rig.worker.request_stop("s").result(timeout=1)
    rig.worker.set_model(None)
    assert rig.wait_for(lambda s: s.policy.state == "none")


def test_a_replaced_model_and_a_closing_worker_end_their_process(rig):
    first, second = load(rig), load(rig)
    assert first.closed and not second.closed
    rig.worker.shutdown()
    assert second.closed
    with pytest.raises(RuntimeError, match="shutting down"):  # its process would be left behind
        load(rig)


@pytest.mark.parametrize("fault", [None, "policy_dies", "policy_nan", "policy_slow"])
def test_the_real_process_drives_and_its_failures_stop_the_arm(rig, fault):
    load(rig, PolicyClient(fake_command(fault)))
    assert rig.wait_for(lambda s: s.policy.state == "ready", timeout=10)
    go_to_start(rig)
    assert isinstance(begin(rig, seconds=1.5), Ack)
    assert rig.wait_for(lambda s: s.state is State.IDLE, timeout=8)
    snap = rig.worker.snapshot()
    assert (snap.policy.message is None) == (fault is None)
    # the emergency stop works, whatever the model did
    assert isinstance(rig.worker.request_estop("e").result(timeout=1), Ack)
    assert rig.state is State.ESTOP


def test_a_command_of_the_old_kind_is_refused_during_a_run(rig):
    load(rig)
    running(rig)
    for command in (C.TELEOP_START, C.REST_GO, C.DISCONNECT, C.POLICY_HOME, C.RECORD_START):
        reply = rig.worker.submit(Command(type=command)).result(timeout=2)
        assert isinstance(reply, ErrorMsg) and reply.code is ErrorCode.BUSY
    assert rig.state is State.POLICY


def test_the_job_queue_of_the_agent_asks_whether_a_model_runs(rig):
    from armlab.agent.runtime import AgentRuntime

    runtime = AgentRuntime(rig.worker, safety=SafetyConfig())
    load(rig)
    assert not runtime.model_running()
    running(rig)
    assert runtime.model_running() and runtime.jobs._model_running()
