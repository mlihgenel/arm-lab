"""Starting a recording while the arm follows. Opening a dataset can take seconds, and a control gap
of ``worker_tick_timeout_ms`` latches the emergency stop, so the arm is held first."""

from __future__ import annotations

import threading
import time

import pytest

from armlab.config import SafetyConfig
from armlab.protocol import Ack, Command, CommandType, ErrorCode, ErrorMsg, State
from tests.test_recording import Factory, phase, record_one, start, wait_phase
from tests.test_worker import Rig

C = CommandType
STRICT = SafetyConfig(approach_speed=60, approach_max_s=1.0, worker_tick_timeout_ms=500)


@pytest.fixture(autouse=True)
def short_episodes(monkeypatch):
    monkeypatch.setattr("armlab.recording.MIN_EPISODE_S", 0.1)


class SlowFactory(Factory):
    """Opens a dataset only when told to."""

    def __init__(self):
        super().__init__()
        self.opening, self.go = threading.Event(), threading.Event()
        self.go.set()

    def __call__(self, *args, **kw):
        self.opening.set()
        assert self.go.wait(10)
        return super().__call__(*args, **kw)


@pytest.fixture
def following(tmp_path):
    factory = SlowFactory()
    rig = Rig(safety=STRICT, dataset_factory=factory, write_root=tmp_path / "datasets")
    rig.cmd(C.CONNECT)
    rig.cmd(C.TELEOP_START)
    assert wait_phase(rig, "follow")
    yield rig, factory, tmp_path / "datasets"
    factory.go.set()
    rig.close()


def start_later(rig, name="demo"):
    """record_start without waiting for the answer."""
    args = {"dataset": name, "task": "t", "episodes": 2, "episode_s": 0.3, "countdown_s": 0}
    return rig.worker.submit(Command(type=C.RECORD_START, args=args))


def test_a_recording_starts_while_teleop_runs(following):
    rig, factory, _ = following
    assert isinstance(start(rig, episodes=1, episode_s=0.3), Ack)
    record_one(rig)
    assert rig.wait_for(lambda s: s.state == State.IDLE and s.job.dataset is None)
    assert len(factory.made[0].episode_lengths) == 1


def test_the_arm_is_held_while_a_slow_dataset_opens(following):
    """1.5 s is three times the control timeout. Then the arm goes to the leader at its limited
    speed: it does not jump to where the leader has been moved meanwhile."""
    rig, factory, _ = following
    sent = []
    write, read = rig.follower.write_goal, rig.leader.read_positions
    rig.follower.write_goal = lambda goal: (
        sent.append((time.monotonic(), dict(goal))),
        write(goal),
    )[1]
    factory.go.clear()
    answer = start_later(rig)
    assert factory.opening.wait(2)
    assert rig.wait_for(lambda s: s.state == State.IDLE), "the panel shows that the arm is held"
    held_at, before = time.monotonic(), len(sent)
    away = {j: v + 25 for j, v in read().items()}
    rig.leader.read_positions = lambda: dict(away)
    time.sleep(1.5)
    assert len(sent) == before, "no goal is sent while nothing watches the leader"
    held = rig.follower.read_positions()
    factory.go.set()
    assert isinstance(answer.result(timeout=3), Ack)
    assert rig.state != State.ESTOP
    assert wait_phase(rig, "ready")
    first = next(goal for at, goal in sent if at > held_at)
    assert max(abs(first[j] - held[j]) for j in held) < 5, (
        "the first goal is where the arm was held"
    )


@pytest.mark.parametrize("before", ["teleop", "idle"])
def test_a_slow_opening_is_not_shown_as_an_unresponsive_worker(following, before):
    rig, factory, _ = following
    if before == "idle":
        rig.worker.request_stop("s").result(timeout=2)
    factory.go.clear()
    answer = start_later(rig)
    assert factory.opening.wait(2)
    time.sleep(1.0)
    snap = rig.worker.snapshot()
    factory.go.set()
    assert isinstance(answer.result(timeout=3), Ack)
    assert snap.state == State.IDLE and not snap.worker_stale


@pytest.mark.parametrize("problem", ["name", "taken", "camera", "disk"])
def test_a_refused_recording_leaves_teleop_running(following, monkeypatch, problem):
    rig, factory, root = following
    if problem == "camera":
        rig.worker._camera_ok = False
    if problem == "disk":
        monkeypatch.setattr(rig.worker, "_disk_problem", lambda _: "not enough disk space: x")
    (root / "taken").mkdir(parents=True)
    states = []
    set_state = rig.worker._set_state
    rig.worker._set_state = lambda dst: (states.append(dst), set_state(dst))[1]
    res = start(rig, name={"name": "Bad Name", "taken": "taken"}.get(problem, "demo"))
    assert isinstance(res, ErrorMsg) and res.code == ErrorCode.RANGE
    assert not states and rig.state == State.TELEOP and phase(rig) == "follow"
    assert not factory.made


def test_a_dataset_that_does_not_open_leaves_the_arm_held_and_says_so(following):
    rig, _, _ = following

    def broken(*a, **k):
        raise PermissionError("denied")

    rig.worker._dataset_factory = broken
    res = start(rig)
    assert isinstance(res, ErrorMsg) and "Teleop was stopped" in res.message
    assert rig.state == State.IDLE and rig.follower.torque_on


def test_a_command_behind_a_slow_failed_opening_is_still_carried_out(following):
    rig, factory, _ = following

    def slow_and_broken(*a, **k):
        factory.opening.set()
        assert factory.go.wait(10)
        raise PermissionError("denied")

    rig.worker._dataset_factory = slow_and_broken
    factory.go.clear()
    failed = start_later(rig)
    assert factory.opening.wait(2)
    behind = rig.worker.submit(Command(type=C.TELEOP_START, args={}))
    time.sleep(0.8)
    factory.go.set()
    assert isinstance(failed.result(timeout=3), ErrorMsg)
    assert isinstance(behind.result(timeout=3), Ack)


def test_no_recording_when_the_arm_cannot_be_held(following):
    rig, factory, _ = following

    def fails():
        raise RuntimeError("no answer")

    rig.follower.hold = fails
    res = start(rig)
    assert isinstance(res, ErrorMsg)
    assert rig.state == State.ESTOP and not factory.made


@pytest.mark.parametrize("press", ["stop", "estop"])
def test_a_stop_while_the_dataset_opens_wins(following, press):
    rig, factory, _ = following
    factory.go.clear()
    sent = []
    write = rig.follower.write_goal
    answer = start_later(rig)
    assert factory.opening.wait(2)
    rig.follower.write_goal = lambda goal: (sent.append(goal), write(goal))[1]
    pressed = getattr(rig.worker, f"request_{press}")("p")
    factory.go.set()
    pressed.result(timeout=3)
    answer.result(timeout=3)
    assert not sent, "the arm does not start to move after a stop"
    want = State.IDLE if press == "stop" else State.ESTOP
    assert rig.wait_for(lambda s: s.state == want and s.job.dataset is None)
    assert factory.made[0].closed


def test_a_recording_can_start_during_the_approach_of_teleop(tmp_path):
    rig = Rig(safety=STRICT, dataset_factory=Factory(), write_root=tmp_path)
    try:
        rig.cmd(C.CONNECT)
        rig.worker.safety = STRICT.model_copy(update={"approach_speed": 5, "approach_max_s": 3.0})
        rig.cmd(C.TELEOP_START)
        assert phase(rig) == "approach"
        rig.worker.safety = STRICT
        assert isinstance(start(rig), Ack)
        assert wait_phase(rig, "ready")
    finally:
        rig.close()


def test_a_blocked_command_during_teleop_still_latches_the_emergency_stop(following):
    """Only a held arm may wait: the control clock is not renewed for anything else."""
    rig, _, _ = following
    preview = rig.worker._preview_set
    rig.worker._preview_set = lambda cmd: (time.sleep(0.8), preview(cmd))[1]
    rig.cmd(C.PREVIEW_SET, mode="low")
    assert rig.wait_for(lambda s: s.state == State.ESTOP)
