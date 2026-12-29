"""What an AI app may ask of the arm: only the simulated one, only while a person allows it, and
everything that ends it. Checked in the control thread, while the command is carried out."""

from __future__ import annotations

import json
import math
import threading
import time
from contextlib import contextmanager

import numpy as np
import pytest

from armlab import assisted
from armlab.config import SafetyConfig
from armlab.hw.base import JOINTS
from armlab.policy import RunnableModel
from armlab.protocol import Ack, Command, ErrorCode, ErrorMsg, State
from armlab.protocol import CommandType as C
from armlab.replay import Planned
from tests.test_replay import frames, make_set
from tests.test_sim_recording import SimRig
from tests.test_worker import Rig
from tests.test_worker_policy import START, ScriptedModel

CUBE = [0.2, 0.0, 0.0125, 1.0, 0.0, 0.0, 0.0]
MODEL = "0123456789ab"
ASKED = {"name": "Claude", "call": "c1"}


@pytest.fixture
def rig(tmp_path):
    r = SimRig(tmp_path / "sets", "--objects", json.dumps({"cube": CUBE}))
    r.worker._rest_path = tmp_path / "rest.yaml"
    r.worker.set_clients(1)
    assert isinstance(r.cmd(C.CONNECT), Ack)
    assert isinstance(r.cmd(C.REST_SAVE), Ack)
    yield r
    r.worker.shutdown()


def allow(rig, on=True):
    return rig.cmd(C.ASSISTANT_ALLOW, on=on)


def ask(rig, command, call="c1", **args):
    """The way the tools send a command."""
    snap = rig.snap()
    who = {"name": "Claude", "call": call}
    values = {"assistant": who, "stops": snap.stops, "grant": snap.assistant.grant}
    return rig.cmd(command, **{**values, **args})


def why(reply):
    assert isinstance(reply, ErrorMsg), reply
    return reply.message


def plan(rig, pan=40.0, seconds=3.0, **changes):
    start = [rig.snap().joints["follower"][joint] for joint in JOINTS]
    goals = np.tile(np.array(start, dtype=float), (int(60 * seconds), 1))
    goals[:, 0] += np.linspace(0, pan, len(goals))
    values = dict(
        goals=goals, objects={"cube": CUBE}, scene_id="fake_scene_v1", resets=0, gripper_turn=0
    )
    return Planned(**{**values, **changes})


def moving(rig, **changes):
    assert isinstance(allow(rig), Ack)
    assert isinstance(ask(rig, C.SIM_PLAY, plan=plan(rig, **changes)), Ack)
    rig.until(lambda s: s.job.phase == "playing" and s.job.elapsed_s > 0.2)


def still(rig):
    assert rig.snap().state is State.IDLE
    before = rig.arm.goal_positions()
    time.sleep(0.2)
    return rig.arm.goal_positions() == before


def load_episode(rig):
    make_set(rig.root / "set", [frames(np.linspace(15, 35, 91))], source="real")
    (row,) = [d for d in rig.worker.datasets() if d["name"] == "set"]
    rig.worker.load_replay("set", row["dataset_id"], 0)
    return rig.worker._episode.id


def load_model(rig):
    client = ScriptedModel()
    rig.worker.set_model(
        RunnableModel(
            id=MODEL, name="me/model", fps=30.0, start=START, client=client, calibration=None
        )
    )
    return client


def every_command(rig):
    """What an AI app can send, each one with everything else that it needs."""
    episode = load_episode(rig)
    load_model(rig)
    run = {"model": MODEL, "seconds": 5, "look_every_s": 2.8}
    return [
        (C.CONNECT, {}),
        (C.DISCONNECT, {}),
        (C.SIM_SCENE, {"scene": "pencil"}),
        (C.SIM_RESET, {}),
        (C.SIM_GRIPPER, {"turn": 90}),
        (C.REST_GO, {}),
        (C.SIM_PLAY, {"plan": plan(rig)}),
        (C.REPLAY_HOME, {"replay": episode}),
        (C.REPLAY_START, {"replay": episode}),
        (C.POLICY_HOME, {"model": MODEL}),
        (C.POLICY_START, run),
    ]


# ------------------------------------------------------------------ who may, and when


def test_the_list_of_commands_is_exactly_this(rig):
    assert {command for command, _ in every_command(rig)} == assisted.COMMANDS


@pytest.mark.parametrize("arm", ["mock", "real"])
def test_an_arm_that_is_not_simulated_is_never_moved(arm, monkeypatch):
    """Also when the panel allowed it for the simulated arm a moment ago."""
    rig = Rig()
    try:
        rig.worker.set_clients(1)
        rig.cmd(C.CONNECT)
        if arm == "real":
            monkeypatch.setattr(type(rig.worker.device), "is_mock", property(lambda self: False))
        assert not rig.worker.device.is_sim
        assert rig.cmd(C.ASSISTANT_ALLOW, on=True).code is ErrorCode.UNSUPPORTED
        rig.worker._assisted.allowed = True
        goal = dict(rig.follower.goal)
        for command in assisted.COMMANDS:
            reply = rig.cmd(command, assistant=ASKED, stops=rig.worker.snapshot().stops)
            assert why(reply) == assisted.ONLY_SIM and reply.code is ErrorCode.UNSUPPORTED
        assert rig.state is State.IDLE and rig.follower.goal == goal
    finally:
        rig.close()


def test_nothing_goes_without_the_permission_of_a_person(rig):
    assert not rig.snap().assistant.allowed
    for command, args in every_command(rig):
        assert why(ask(rig, command, **args)) == assisted.NOT_ALLOWED
    allow(rig)
    assert rig.snap().assistant.allowed
    allow(rig, on=False)
    assert why(ask(rig, C.SIM_RESET)) == assisted.NOT_ALLOWED
    assert rig.snap().state is State.IDLE


@pytest.mark.parametrize("on", [None, 1, "yes"])
def test_the_permission_is_a_plain_yes_or_no(rig, on):
    assert rig.cmd(C.ASSISTANT_ALLOW, on=on).code is ErrorCode.RANGE
    assert not rig.snap().assistant.allowed


def test_a_command_must_say_how_many_stops_it_knows(rig):
    allow(rig)
    commands = every_command(rig)
    for command, args in commands:
        grant = rig.snap().assistant.grant
        reply = rig.cmd(command, assistant=ASKED, grant=grant, **args)
        assert why(reply) == assisted.STOPPED
        assert why(ask(rig, command, stops=True, **args)) == assisted.STOPPED
        assert why(ask(rig, command, stops=rig.snap().stops - 1, **args)) == assisted.STOPPED
    assert rig.snap().state is State.IDLE


def test_after_a_person_pressed_stop_it_has_to_ask_first(rig, monkeypatch):
    allow(rig)
    rig.worker.request_stop("s").result(1)
    assert why(ask(rig, C.SIM_RESET)) == assisted.ASK_FIRST
    monkeypatch.setattr(assisted, "AFTER_STOP_S", 0.0)
    assert isinstance(ask(rig, C.SIM_RESET), Ack)


def test_its_own_stop_does_not_shut_it_out(rig):
    allow(rig)
    rig.worker.request_stop("s", person=False).result(1)
    assert rig.snap().stops == 1
    assert isinstance(ask(rig, C.SIM_RESET), Ack)


def test_a_person_goes_first(rig):
    allow(rig)
    commands = every_command(rig)
    assert isinstance(rig.cmd(C.TELEOP_START), Ack)
    for command, args in commands:
        reply = ask(rig, command, **args)
        assert isinstance(reply, ErrorMsg) and reply.code is ErrorCode.BUSY
    assert rig.snap().state is State.TELEOP


def test_the_objects_of_a_recording_are_left_alone(rig):
    """A person may put them back while they follow the leader arm, an AI app may not."""
    allow(rig)
    rig.cmd(C.TELEOP_START)
    assert why(ask(rig, C.SIM_RESET)) == assisted.BUSY
    assert isinstance(rig.cmd(C.SIM_RESET), Ack)


def test_it_needs_an_open_panel(rig):
    allow(rig)
    rig.worker.set_clients(0)
    assert why(ask(rig, C.REST_GO)) == assisted.NOT_ALLOWED
    rig.worker.set_clients(1)  # another tab: its person did not allow anything
    assert not rig.snap().assistant.allowed or rig.until(lambda s: not s.assistant.allowed) is None
    assert why(ask(rig, C.REST_GO)) == assisted.NOT_ALLOWED
    rig.worker.set_clients(0)
    assert isinstance(allow(rig), ErrorMsg)


def test_every_other_command_is_refused(rig):
    allow(rig)
    others = set(C) - assisted.COMMANDS - {C.STOP, C.ESTOP}
    assert {C.SIM_JOINTS, C.ESTOP_RESET, C.ASSISTANT_ALLOW} <= others
    for command in others:
        assert isinstance(ask(rig, command, on=True), ErrorMsg)
    assert rig.snap().state is State.IDLE


@pytest.mark.parametrize("who", [None, "Claude", {}, {"name": "x"}, {"name": 1, "call": "a"}])
def test_a_command_that_does_not_say_who_asks_is_refused(rig, who):
    allow(rig)
    assert isinstance(rig.cmd(C.SIM_RESET, assistant=who, stops=rig.snap().stops), ErrorMsg)


# ------------------------------------------------------------------ how a movement ends


def test_the_status_says_who_moves_the_arm(rig):
    assert rig.snap().assistant.moving is None
    moving(rig, seconds=1.0)
    told = rig.snap().assistant
    assert (told.moving, told.call, told.ended) == ("Claude", "c1", None)
    rig.until(lambda s: s.state is State.IDLE)
    told = rig.snap().assistant
    assert (told.moving, told.call, told.ended) == (None, "c1", "done")
    assert rig.snap().joints["follower"]["shoulder_pan"] == pytest.approx(40, abs=2)
    rig.cmd(C.REST_GO)  # by the person
    assert rig.snap().assistant.moving is None
    assert rig.snap().state is State.PARKING


def test_stop_ends_it_and_it_does_not_go_on(rig):
    moving(rig)
    known = rig.snap().stops
    assert isinstance(rig.worker.request_stop("s").result(1), Ack)
    assert still(rig) and rig.snap().assistant.ended == "stop"
    assert why(ask(rig, C.REST_GO, stops=known)) == assisted.STOPPED
    assert why(ask(rig, C.REST_GO)) == assisted.ASK_FIRST


def test_the_emergency_stop_also_takes_the_permission_away(rig):
    moving(rig)
    assert isinstance(rig.worker.request_estop("e").result(1), Ack)
    told = rig.snap()
    assert told.state is State.ESTOP and told.assistant.ended == "estop"
    assert not told.assistant.allowed
    rig.cmd(C.ESTOP_RESET)
    assert why(ask(rig, C.REST_GO)) == assisted.NOT_ALLOWED


def test_taking_the_permission_away_stops_the_arm(rig):
    moving(rig)
    assert isinstance(allow(rig, on=False), Ack)
    assert still(rig) and rig.snap().assistant.ended == "stop"


@pytest.mark.parametrize("command", [C.SIM_PLAY, C.REST_GO])
def test_it_stops_when_the_panel_is_closed(rig, command):
    if command is C.REST_GO:  # a way home that takes a while
        moving(rig, pan=90.0, seconds=1.0)
        rig.until(lambda s: s.state is State.IDLE)
        assert isinstance(ask(rig, command), Ack)
    else:
        moving(rig)
    rig.worker.set_clients(0)
    rig.worker.client_gone()
    rig.until(lambda s: s.state is State.IDLE, timeout=0.5)
    told = rig.snap().assistant
    assert still(rig) and told.ended == "problem" and "panel" in told.message
    assert not told.allowed


def test_a_way_home_of_a_person_goes_on_without_a_panel(rig):
    """As before: only what an AI app asked for is stopped then."""
    moving(rig, pan=90.0, seconds=1.0)
    rig.until(lambda s: s.state is State.IDLE)
    assert isinstance(rig.cmd(C.REST_GO), Ack)
    rig.worker.set_clients(0)
    rig.worker.client_gone()
    time.sleep(0.2)
    assert rig.snap().state is State.PARKING


def test_it_stops_when_nobody_waits_for_it_any_more(rig):
    moving(rig)
    rig.worker.assistant_gone("another")
    time.sleep(0.1)
    assert rig.snap().state is State.REPLAY
    rig.worker.assistant_gone("c1")
    rig.until(lambda s: s.state is State.IDLE, timeout=0.5)
    assert still(rig) and rig.snap().assistant.ended == "problem"
    assert why(ask(rig, C.REST_GO)) == assisted.GONE  # what was still on its way
    assert isinstance(ask(rig, C.REST_GO, call="c2"), Ack)


def test_what_a_person_does_goes_on_when_an_app_is_gone(rig):
    moving(rig)
    rig.worker.request_stop("s").result(1)
    rig.cmd(C.TELEOP_START)
    rig.worker.assistant_gone("c1")
    allow(rig, on=False)
    time.sleep(0.2)
    assert rig.snap().state is State.TELEOP


def test_a_lost_simulation_is_a_problem(rig):
    moving(rig)
    rig.arm._proc.kill()
    rig.until(lambda s: s.state is State.ERROR)
    assert rig.snap().assistant.ended == "problem" and rig.snap().assistant.moving is None


# ------------------------------------------------------------------ a plan


def test_a_plan_is_not_played_after_something_moved(rig):
    allow(rig)
    late = [CUBE[0] + 0.02, *CUBE[1:]]
    for changes in ({"objects": {"cube": late}}, {"objects": {"ball": CUBE}}, {"resets": 1}):
        assert why(ask(rig, C.SIM_PLAY, plan=plan(rig, **changes))) == assisted.MOVED
    other = plan(rig)
    other.goals[:, 2] += 20
    assert why(ask(rig, C.SIM_PLAY, plan=other)) == assisted.MOVED
    for changes in ({"scene_id": "other"}, {"gripper_turn": 90}):
        assert why(ask(rig, C.SIM_PLAY, plan=plan(rig, **changes))) == assisted.MOVED
    assert rig.snap().state is State.IDLE


def test_only_the_agent_itself_can_hand_over_a_plan(rig):
    """A request through HTTP has only JSON."""
    allow(rig)
    for wrong in (None, "x", {"goals": [[0] * 6] * 9}):
        assert ask(rig, C.SIM_PLAY, plan=wrong).code is ErrorCode.RANGE
    assert isinstance(rig.cmd(C.SIM_PLAY, plan=plan(rig)), ErrorMsg)  # nobody said who asks


def test_a_plan_is_as_slow_as_every_other_movement(rig):
    rig.worker.safety = SafetyConfig(worker_tick_timeout_ms=5000, policy_max_speed=20)
    allow(rig)
    assert isinstance(ask(rig, C.SIM_PLAY, plan=plan(rig, pan=30, seconds=0.5)), Ack)
    began = time.monotonic()
    rig.until(lambda s: s.state is State.IDLE)
    assert time.monotonic() - began > 1.2


def test_a_plan_leaves_the_loaded_episode_as_it_was(rig):
    episode = load_episode(rig)
    moving(rig, seconds=0.5)
    rig.until(lambda s: s.state is State.IDLE)
    told = rig.snap().replay
    assert told.id == episode and told.ended is None and told.message is None


# ------------------------------------------------------------------ models and rounds


def at_start(rig, **args):
    load_model(rig)
    assert isinstance(rig.cmd(C.POLICY_HOME, model=MODEL), Ack)
    rig.until(lambda s: s.state is State.IDLE and s.policy.at_start, timeout=8)
    return {"model": MODEL, "seconds": 5, "look_every_s": 2.8, **args}


def test_a_run_of_a_model_says_who_asked_for_it(rig):
    run = at_start(rig)
    assert isinstance(rig.cmd(C.POLICY_START, **{**run, "seconds": 1}), Ack)
    rig.until(lambda s: s.policy.attempt and s.state is State.IDLE)
    assert rig.snap().policy.attempt_by is None
    assert isinstance(rig.cmd(C.POLICY_HOME, model=MODEL), Ack)
    rig.until(lambda s: s.state is State.IDLE and s.policy.at_start, timeout=8)
    allow(rig)
    assert isinstance(ask(rig, C.POLICY_START, **{**run, "seconds": 1}), Ack)
    rig.until(lambda s: s.policy.attempt and s.state is State.IDLE)
    told = rig.snap()
    assert told.policy.attempt_by == "Claude" and told.assistant.ended == "done"


def test_its_runs_are_no_tries_of_an_evaluation_round(rig):
    run = at_start(rig, trial="0123456789ab/0")
    allow(rig)
    assert why(ask(rig, C.POLICY_START, **run)) == assisted.NO_ROUND
    assert isinstance(rig.cmd(C.POLICY_START, **run), Ack)
    assert not rig.snap().assistant.allowed  # the round of a person goes on undisturbed


def test_a_permission_without_a_panel_is_worth_nothing():
    """It goes with the panel anyway; this holds if the two ever come apart."""
    guard = assisted.Assisted()
    guard.allow()
    now = {"state": State.IDLE, "stops": 0, "now": 100.0}
    args = {"assistant": ASKED, "stops": 0, "grant": guard.grant}
    assert guard.refusal(C.REST_GO, args, clients=1, **now) is None
    assert guard.refusal(C.REST_GO, args, clients=0, **now) == assisted.NOT_ALLOWED


# ------------------------------------------------------------------ found in the review


def test_an_emergency_stop_of_the_agent_itself_takes_the_permission_away(rig):
    moving(rig)
    rig.worker._last_tick = time.perf_counter() - 60  # as if the control loop had stood still
    rig.until(lambda s: s.state is State.ESTOP)
    told = rig.snap().assistant
    assert told.ended == "estop" and not told.allowed
    rig.cmd(C.ESTOP_RESET)
    assert why(ask(rig, C.REST_GO)) == assisted.NOT_ALLOWED


def test_a_permission_that_was_under_way_does_not_pass_to_the_next_person(rig):
    """One tab asks for it and gives up control; another takes control before it is read."""
    with held(rig):
        waiting = rig.worker.submit(Command(type=C.ASSISTANT_ALLOW, args={"on": True}))
        rig.worker.set_clients(0)
        rig.worker.set_clients(1)
    assert isinstance(waiting.result(2), ErrorMsg)
    assert not rig.snap().assistant.allowed
    assert isinstance(allow(rig), Ack)  # the new person can


@pytest.mark.parametrize("command", [C.SIM_PLAY, C.REST_GO])
def test_it_stops_also_when_a_panel_is_back_at_once(rig, command):
    moving(rig, **({} if command is C.SIM_PLAY else {"pan": 90.0, "seconds": 1.0}))
    if command is C.REST_GO:
        rig.until(lambda s: s.state is State.IDLE)
        assert isinstance(ask(rig, command), Ack)
    with held(rig):
        rig.worker.set_clients(0)
        rig.worker.set_clients(1)
    rig.until(lambda s: s.state is State.IDLE, timeout=0.5)
    told = rig.snap().assistant
    assert still(rig) and told.ended == "problem" and "panel" in told.message


def test_a_plan_is_not_played_after_an_object_was_turned(rig):
    """It may still lie in the same place: the fingers would close on its long side."""
    allow(rig)
    turned = [*CUBE[:3], math.cos(math.radians(10)), 0.0, 0.0, math.sin(math.radians(10))]
    assert why(ask(rig, C.SIM_PLAY, plan=plan(rig, objects={"cube": turned}))) == assisted.MOVED
    same = [*CUBE[:3], -1.0, 0.0, 0.0, 0.0]  # the same turn, written the other way
    assert isinstance(ask(rig, C.SIM_PLAY, plan=plan(rig, objects={"cube": same})), Ack)


def test_the_objects_and_the_number_of_resets_are_of_the_same_moment(rig, monkeypatch):
    """A reset between the two would give new places with the old number."""
    pose, late = rig.worker.follower.live_pose, []

    def slow():
        if not late:
            late.append(rig.worker.follower.scene_resets)
            rig.cmd(C.SIM_RESET)
            rig.until(lambda s: rig.worker.follower.scene_resets > late[0])
        return pose()

    monkeypatch.setattr(rig.worker.follower, "live_pose", slow)
    assert rig.worker.scene_now()["resets"] == late[0] + 1


@contextmanager
def held(rig):
    """The control thread stands still meanwhile, as in a slow step."""
    inside, go = threading.Event(), threading.Event()
    step = rig.worker._process_fast

    def wait():
        inside.set()
        go.wait(2)
        return step()

    rig.worker._process_fast = wait
    assert inside.wait(2)
    try:
        yield
    finally:
        rig.worker._process_fast = step
        go.set()


def test_a_permission_is_only_good_for_what_was_asked_under_it(rig):
    """Taken back and given again: what an app began under the first one does not go on."""
    allow(rig)
    first = rig.snap().assistant.grant
    allow(rig)
    assert rig.snap().assistant.grant == first  # given twice, never taken back
    allow(rig, on=False)
    allow(rig)
    assert rig.snap().assistant.grant != first
    for command, args in every_command(rig):
        assert why(ask(rig, command, **args, grant=first)) == assisted.OTHER_GRANT
        assert why(ask(rig, command, **args, grant=None)) == assisted.OTHER_GRANT
    assert rig.snap().state is State.IDLE
    assert isinstance(ask(rig, C.SIM_PLAY, plan=plan(rig)), Ack)


def test_two_agents_or_arms_never_give_the_same_permission():
    """Another arm has another guard: a number that began at one again would open the new one."""
    one, two = assisted.Assisted(), assisted.Assisted()
    one.allow()
    two.allow()
    assert one.grant != two.grant


def test_real_backend_never_opens_for_assistant_connect(monkeypatch):
    rig = Rig()
    calls = []
    try:
        monkeypatch.setattr(type(rig.worker.device), "is_mock", property(lambda self: False))
        monkeypatch.setattr(rig.follower, "connect", lambda: calls.append("follower"))
        rig.worker.set_clients(1)
        rig.worker._assisted.allowed = True
        assert why(rig.cmd(C.CONNECT, assistant=ASKED, stops=0)) == assisted.ONLY_SIM
        assert calls == []
    finally:
        rig.close()


def test_sim_connect_never_opens_a_physical_leader(rig, monkeypatch):
    assert isinstance(rig.cmd(C.DISCONNECT), Ack)
    assert isinstance(allow(rig), Ack)
    calls = []
    monkeypatch.setattr(rig.worker.device.teleop, "type", "so101_leader")
    monkeypatch.setattr(rig.worker.leader, "connect", lambda: calls.append("leader"))
    monkeypatch.setattr(rig.worker, "_not_plugged_in", lambda: [])
    assert isinstance(ask(rig, C.CONNECT), Ack)
    assert rig.snap().leader_missing and rig.snap().state is State.IDLE
    assert calls == []


@pytest.mark.parametrize(
    "state",
    [
        State.RECORDING,
        State.RESETTING,
        State.SAVING,
        State.POLICY,
        State.REPLAY,
        State.PARKING,
        State.CONNECTING,
        State.TELEOP,
        State.ESTOP,
    ],
)
@pytest.mark.parametrize("command", [C.CONNECT, C.DISCONNECT, C.SIM_SCENE])
def test_environment_commands_are_refused_in_busy_or_locked_control_states(state, command):
    permission = assisted.Assisted()
    permission.allow()
    assert (
        permission.refusal(
            command,
            {"assistant": ASKED, "stops": 0, "grant": permission.grant},
            state=state,
            stops=0,
            clients=1,
            now=time.perf_counter(),
        )
        == assisted.BUSY
    )
