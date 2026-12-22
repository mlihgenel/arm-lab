"""Running a trained model: its process, and how its plans become goals (armlab/policy.py)."""

import time

import numpy as np
import pytest

from armlab.hw.base import JOINTS
from armlab.motion import limit_step
from armlab.policy import (
    ChunkPlayer,
    Plan,
    PolicyClient,
    PolicyRun,
    PolicyStatus,
    RunnableModel,
    fake_command,
)

FPS = 30


def ramp(at, start=0.0, step=1.0, rows=100):
    """A plan whose joints all rise by ``step`` each frame."""
    line = start + step * np.arange(rows, dtype=float)
    return Plan(at, np.repeat(line[:, None], len(JOINTS), axis=1))


# ------------------------------------------------------------------ player


def test_a_plan_is_played_by_the_time_of_its_observation():
    player = ChunkPlayer(FPS)
    assert player.goal(10.0) is None
    player.add(ramp(at=10.0), now=10.2)  # the answer took 0.2 s: six frames have passed
    assert player.goal(10.2)[0] == pytest.approx(6.0)
    assert player.goal(10.2 + 0.5 / FPS)[0] == pytest.approx(6.5)  # between two frames


def test_the_last_action_is_held_when_the_plan_has_ended():
    player = ChunkPlayer(FPS)
    player.add(ramp(at=0.0, rows=30), now=0.0)
    assert player.left(0.0) == pytest.approx(29 / FPS)
    assert player.goal(5.0)[0] == pytest.approx(29.0)
    assert player.left(5.0) < 0


def test_a_new_plan_takes_over_smoothly():
    player = ChunkPlayer(FPS, blend_s=0.2)
    player.add(ramp(at=0.0, step=0.0), now=0.0)
    player.add(ramp(at=1.0, start=10.0, step=0.0), now=1.0)
    values = [player.goal(1.0 + t)[0] for t in (0.0, 0.05, 0.1, 0.15, 0.2, 0.3)]
    assert values[0] == pytest.approx(0.0) and values[2] == pytest.approx(5.0)
    assert values == sorted(values) and values[-2:] == pytest.approx([10.0, 10.0])


def test_a_plan_that_arrives_during_a_change_does_not_jump():
    player = ChunkPlayer(FPS, blend_s=0.2)
    player.add(ramp(at=0.0, step=0.0), now=0.0)
    player.add(ramp(at=1.0, start=10.0, step=0.0), now=1.0)
    before = player.goal(1.1)[0]
    player.add(ramp(at=1.1, start=-10.0, step=0.0), now=1.1)
    assert player.goal(1.1)[0] == pytest.approx(before)


def test_an_older_plan_never_replaces_a_newer_one():
    player = ChunkPlayer(FPS)
    player.add(ramp(at=2.0, start=5.0, step=0.0), now=2.0)
    player.add(ramp(at=1.0, start=50.0, step=0.0), now=2.1)
    assert player.goal(3.0)[0] == pytest.approx(5.0)


def test_a_goal_moves_each_joint_no_faster_than_allowed():
    before = {"shoulder_pan": 0.0, "gripper": 50.0, "elbow_flex": 1.0}
    goal = {"shoulder_pan": 40.0, "gripper": 0.0, "elbow_flex": 2.0}
    assert limit_step(before, goal, 2.5) == {
        "shoulder_pan": 2.5,
        "gripper": 47.5,
        "elbow_flex": 2.0,
    }


# ------------------------------------------------------------------ process


def observation(pan=0.0):
    obs = {f"{j}.pos": 0.0 for j in JOINTS} | {"shoulder_pan.pos": pan}
    return obs | {"front": np.zeros((48, 64, 3), dtype=np.uint8)}


def wait(check, seconds=10.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if value := check():
            return value
        time.sleep(0.005)
    raise AssertionError("it did not happen in time")


@pytest.fixture
def start():
    clients = []

    def begin(fault=None, **kwargs):
        client = PolicyClient(fake_command(fault), **kwargs)
        clients.append(client)
        return client

    yield begin
    for client in clients:
        client.close()


def ready(client):
    wait(lambda: client.status(time.perf_counter()).state == "ready")
    return client


def test_a_question_is_answered_with_a_plan_of_its_time(start):
    client = ready(start())
    at = time.perf_counter()
    assert client.ask(observation(), at)
    assert not client.ask(observation(), at)  # one question at a time
    plan = wait(client.take)
    assert plan.at == at and plan.actions.shape == (100, len(JOINTS))
    assert client.take() is None
    assert client.ask(observation(), at)


def test_asking_never_waits_for_the_model(start):
    client = ready(start("policy_slow"))
    t0 = time.perf_counter()
    client.ask(observation(), t0)
    assert client.take() is None
    assert time.perf_counter() - t0 < 0.05


def test_an_answer_from_before_a_stop_is_thrown_away(start):
    client = ready(start())
    client.ask(observation(), 1.0)
    client.forget()
    time.sleep(0.3)
    assert client.take() is None
    assert client.ask(observation(), 2.0)
    assert wait(client.take).at == 2.0


@pytest.mark.parametrize("fault", ["policy_dies", "policy_nan"])
def test_a_model_that_fails_is_reported(start, fault):
    client = ready(start(fault))
    client.ask(observation(), 0.0)
    status = wait(lambda: (s := client.status(time.perf_counter())).state == "failed" and s)
    assert status.message and client.take() is None
    assert not client.ask(observation(), 0.0)


def test_a_model_that_never_answers_is_given_up(start):
    client = ready(start("policy_hangs", stuck_s=0.2))
    client.ask(observation(), 0.0)
    status = wait(lambda: (s := client.status(time.perf_counter())).state == "failed" and s)
    assert "did not answer" in status.message
    wait(lambda: client.process.poll() is not None)


def test_a_model_that_cannot_be_loaded_says_why(start, tmp_path):
    from armlab.policy import model_command

    client = PolicyClient(model_command(tmp_path / "nothing"))
    try:
        s = wait(lambda: (s := client.status(time.perf_counter())).state == "failed" and s, 60)
        assert s.message
    finally:
        client.close()


def test_the_process_ends_with_its_owner(start):
    client = ready(start())
    client.close()
    assert client.process.poll() is not None
    assert client.status(time.perf_counter()).state == "closed"


def test_a_slow_first_answer_does_not_make_the_arm_skip_the_beginning():
    """The arm waited at its start pose: the time of the answer was not played."""
    rows = np.tile(np.arange(100, dtype=float)[:, None], (1, len(JOINTS)))

    class Model:
        waiting = False
        plan = None

        def ask(self, observation, at):
            return True

        def take(self):
            plan, self.plan = self.plan, None
            return plan

        def status(self, now):
            return PolicyStatus("ready")

    client = Model()
    model = RunnableModel("0" * 12, "m", 30.0, dict.fromkeys(JOINTS, 0.0), None, client)
    run = PolicyRun(
        model,
        seconds=20,
        look_every_s=2.8,
        max_speed=1000,
        position=dict.fromkeys(JOINTS, 0.0),
        now=100.0,
    )
    assert run.step(100.0, dict) is None
    client.plan = Plan(100.0, rows)
    goal = run.step(102.0, dict)  # two seconds later
    assert goal["elbow_flex"] == pytest.approx(0, abs=0.1)
    run.sent(goal)
    goal = run.step(102.1, dict)
    assert goal["elbow_flex"] == pytest.approx(3, abs=0.1)
    # later answers belong to the moment of their picture: the arm went on meanwhile
    client.plan = Plan(102.1, rows)
    for i in range(1, 11):
        run.sent(goal)
        goal = run.step(102.1 + i / 20, dict)
    assert goal["elbow_flex"] == pytest.approx(15, abs=0.2)
