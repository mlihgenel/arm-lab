"""The tools with which an AI app moves the simulated arm, against a worker and a made-up
simulation. Whether a movement is allowed is tested in test_worker_assistant.py."""

from __future__ import annotations

import asyncio
import json
import subprocess
import threading
import time

import numpy as np
import pytest

from armlab import assisted, modelload
from armlab.agent.runtime import AgentRuntime
from armlab.assistant import moves, status
from armlab.assistant.keys import Key
from armlab.assistant.registry import Registry
from armlab.hw.base import JOINTS
from armlab.jobs.manager import JobManager, Refused
from armlab.policy import RunnableModel
from armlab.protocol import Ack, FailureHint, State
from armlab.protocol import CommandType as C
from tests.test_replay import frames, make_set
from tests.test_sim_recording import SimRig
from tests.test_web_app import FakeWorker
from tests.test_worker_policy import START, ScriptedModel

CUBE = [0.2, 0.0, 0.0125, 1.0, 0.0, 0.0, 0.0]
MODEL = "0123456789ab"
KEY = Key("k1", "Claude", "act", 1.0)


class Planner:
    """Turns the base and comes back. ``why``: it finds nothing."""

    why: str | None = None
    seconds = 1.0

    def __init__(self):
        self.asked, self.closed = [], 0
        self.wait = threading.Event()
        self.wait.set()

    def run(self, request, given_up=lambda: False):
        self.asked.append(request)
        self.given_up = given_up
        self.wait.wait(5)
        if self.why:
            raise Refused(self.why)
        begin = [request["now"]["joints"][joint] for joint in JOINTS]
        goals = np.tile(np.array(begin, dtype=float), (int(60 * self.seconds), 1))
        goals[:, 0] += 20 * np.sin(np.linspace(0, np.pi, len(goals)))
        return {"fps": 60, "goals": goals.tolist()}

    def close(self):
        self.closed += 1
        self.wait.set()


class Lab:
    def __init__(self, tmp_path):
        self.rig = SimRig(tmp_path / "sets", "--objects", json.dumps({"cube": CUBE}))
        self.worker = self.rig.worker
        self.worker._rest_path = tmp_path / "rest.yaml"
        self.runtime, self.planner = AgentRuntime(self.worker), Planner()
        self.jobs = JobManager()
        self.checker = type(
            "Checker", (), {"run": lambda self, params, gone: {"ok": True, "problems": []}}
        )()
        tools = [
            *moves.tools(self.runtime, self.jobs, self.planner, self.checker),
            *status.tools(self.runtime, self.jobs),
        ]
        self.registry = Registry(tools)

    async def acall(self, name, key=KEY, **arguments):
        return (await self.registry.call(name, arguments, key)).reply

    def call(self, name, key=KEY, **arguments):
        return asyncio.run(self.acall(name, key, **arguments))

    def refused(self, name, **arguments):
        reply = self.call(name, **arguments)
        assert reply["ok"] is False, reply
        return reply["error"]

    def result(self, name, **arguments):
        reply = self.call(name, **arguments)
        assert reply["ok"] is True, reply
        return reply["result"]

    async def moving(self):
        while self.runtime.snapshot().assistant.moving is None:
            await asyncio.sleep(0.02)

    def allow(self):
        assert isinstance(self.rig.cmd(C.ASSISTANT_ALLOW, on=True), Ack)
        self.rig.until(lambda s: s.assistant.allowed)


@pytest.fixture
def lab(tmp_path, monkeypatch):
    for name in ("CONFIG", "DATA", "STATE"):
        monkeypatch.setenv(f"ARMLAB_{name}_DIR", str(tmp_path / name.lower()))
    made = Lab(tmp_path)
    made.runtime.set_clients(1)
    assert isinstance(made.rig.cmd(C.CONNECT), Ack)
    assert isinstance(made.rig.cmd(C.REST_SAVE), Ack)
    made.allow()
    yield made
    made.worker.shutdown()


# ------------------------------------------------------------------ looking


def test_the_table_as_it_is_now(lab):
    found = lab.result("sim_scene_now")
    assert found["objects"] == [
        {
            "id": "cube",
            "shape": "box",
            "fixed": False,
            "at": [0.2, 0.0],
            "height_m": round(CUBE[2], 3),
            "in": None,
        }
    ]
    assert found["containers"][0]["id"] == "bin"
    assert (found["task"]["put"], found["task"]["in"]) == ("cube", "bin")
    assert (found["scene"], found["state"], found["ai_apps_may_move"]) == ("cube", "IDLE", True)


@pytest.mark.parametrize(
    ("at", "inside"),
    [((0.18, 0.17, 0.02), True), ((0.18, 0.05, 0.02), False), ((0.18, 0.17, 0.2), False)],
)
def test_which_container_something_is_in(at, inside):
    from armlab.sim.scenestore import SceneStore

    (box,) = SceneStore().get("cube").containers
    assert moves._inside(box, *at) is inside


def test_without_a_simulated_arm_there_is_no_table():
    registry = Registry(moves.tools(AgentRuntime(FakeWorker()), None, Planner()))
    for name in ("sim_scene_now", "sim_home", "sim_pick_place"):
        reply = asyncio.run(registry.call(name, {}, KEY)).reply
        assert reply == {"ok": False, "error": moves.NOT_SIM}


# ------------------------------------------------------------------ moving


def test_take_the_object_of_the_task_and_put_it_away(lab):
    found = lab.result("sim_pick_place")
    assert (found["object"], found["into"], found["ended"]) == ("cube", "bin", "done")
    (request,) = lab.planner.asked
    assert (request["put"], request["into"]) == ("cube", "bin")
    assert request["now"]["objects"]["cube"][:3] == pytest.approx(CUBE[:3])
    assert {"max_speed", "max_relative_target", "joint_margin_deg", "gripper_turn"} < set(
        request["now"]
    )
    assert lab.runtime.snapshot().state is State.IDLE


def test_the_request_is_one_that_the_planner_understands(lab):
    pytest.importorskip("mujoco")
    from armlab.sim import pickplace

    lab.call("sim_pick_place")
    found = pickplace.plan(json.loads(json.dumps(lab.planner.asked[0])))
    assert found["goals"]


def test_what_is_not_there_is_not_taken(lab):
    assert "cube" in lab.refused("sim_pick_place", object="spoon")
    assert "bin" in lab.refused("sim_pick_place", into="cup")
    assert not lab.planner.asked


def test_why_there_is_no_way_is_told_and_nothing_moves(lab):
    lab.planner.why = 'The arm does not reach "cube" where it lies now.'
    assert lab.refused("sim_pick_place") == lab.planner.why
    assert lab.runtime.snapshot().assistant.call is None


def test_what_was_moved_while_a_way_was_looked_for_is_not_taken(lab):
    async def both():
        lab.planner.wait.clear()
        asked = asyncio.ensure_future(lab.acall("sim_pick_place"))
        while not lab.planner.asked:
            await asyncio.sleep(0.02)
        await asyncio.to_thread(lab.rig.cmd, C.SIM_RESET)
        await asyncio.sleep(0.3)
        lab.planner.wait.set()
        return await asked

    assert asyncio.run(both())["error"] == assisted.MOVED


def test_new_places_for_the_objects(lab):
    before = lab.worker.follower.scene_resets
    assert [row["id"] for row in lab.result("sim_reset")["objects"]] == ["cube"]
    assert lab.worker.follower.scene_resets == before + 1


def test_to_the_rest_pose(lab):
    assert lab.result("sim_home") == {"ended": "done"}


def test_an_arm_without_a_rest_pose_says_who_can_save_one(lab, monkeypatch):
    monkeypatch.setattr(lab.worker, "_rest", None)
    lab.rig.until(lambda s: not s.rest.valid)
    assert lab.refused("sim_home") == moves.NO_REST


def test_play_an_episode(lab):
    make_set(lab.rig.root / "set", [frames(np.linspace(15, 35, 61))], source="real")
    found = lab.result("sim_replay", dataset="set", episode=1)
    assert (found["ended"], found["episode"]) == ("done", 1)
    assert lab.runtime.snapshot().replay.episode == 0
    assert "no such dataset" in lab.refused("sim_replay", dataset="other", episode=1)
    assert lab.call("sim_replay", dataset="set", episode=7)["ok"] is False
    assert lab.call("sim_replay", dataset="set", episode=0)["ok"] is False


def scripted(lab, monkeypatch):
    client = ScriptedModel()

    def load(runtime, jobs, run_id, guard=None):
        if guard is not None:
            guard()
        if run_id != MODEL:
            raise KeyError(run_id)
        with runtime.operation() as worker:
            worker.set_model(
                RunnableModel(
                    id=MODEL, name="me/model", fps=30, start=START, client=client, calibration=None
                )
            )

    monkeypatch.setattr(modelload, "load", load)
    return client


def test_run_a_trained_model(lab, monkeypatch):
    scripted(lab, monkeypatch)
    found = lab.result("sim_run_model", model=MODEL, seconds=1)
    assert found["ended"] == "done" and found["seconds"] >= 0.9
    policy = lab.runtime.snapshot().policy
    assert policy.attempt_by == "Claude" and policy.attempt_trial is None
    assert "no such model" in lab.refused("sim_run_model", model="ffffffffffff")
    for seconds in (0, 61):
        assert lab.call("sim_run_model", model=MODEL, seconds=seconds)["ok"] is False


# ------------------------------------------------------------------ what ends it


def test_without_the_permission_nothing_is_even_worked_out(lab):
    lab.rig.cmd(C.ASSISTANT_ALLOW, on=False)
    lab.rig.until(lambda s: not s.assistant.allowed)
    for name, args in (
        ("sim_reset", {}),
        ("sim_home", {}),
        ("sim_pick_place", {}),
        ("sim_replay", {"dataset": "set", "episode": 1}),
        ("sim_run_model", {"model": MODEL}),
    ):
        assert lab.refused(name, **args) == assisted.NOT_ALLOWED
    assert not lab.planner.asked


def test_a_key_that_may_only_look_moves_nothing(lab):
    look = Key("k2", "Other", "look", 1.0)
    for name in ("sim_reset", "sim_home", "sim_pick_place", "sim_replay", "sim_run_model"):
        assert lab.call(name, look)["ok"] is False
    assert lab.call("sim_scene_now", look)["ok"] is True


def during(lab, act):
    """``act`` while the arm moves; the answer of the tool."""

    async def both():
        asked = asyncio.ensure_future(lab.acall("sim_pick_place"))
        await lab.moving()
        await act()
        return await asked

    lab.planner.seconds = 6.0
    return asyncio.run(both())


def test_a_person_who_presses_stop_is_asked_first(lab):
    async def press():
        await asyncio.wrap_future(lab.runtime.request_stop("s"))

    result = during(lab, press)["result"]
    assert result["ended"] == "stop" and result["next"] == moves.ASK
    assert lab.refused("sim_home") == assisted.ASK_FIRST


def test_a_stop_of_the_app_itself_lets_it_go_on(lab):
    async def press():
        assert (await lab.acall("arm_stop"))["ok"] is True

    assert during(lab, press)["result"]["ended"] == "stop"
    assert lab.result("sim_home") == {"ended": "done"}


def test_the_emergency_stop_ends_it_and_the_permission(lab):
    async def press():
        await asyncio.wrap_future(lab.runtime.request_estop("e"))

    assert during(lab, press)["result"]["ended"] == "estop"
    assert lab.runtime.snapshot().assistant.allowed is False


def test_a_stop_between_two_steps_ends_the_rest(lab, monkeypatch):
    """The arm went to the start of the model; the person pressed Stop before it began."""
    client = scripted(lab, monkeypatch)
    real = moves.Try.move

    async def move(self, cmd, within, /, **args):
        if cmd is C.POLICY_START:
            await asyncio.wrap_future(lab.runtime.request_stop("s"))
        return await real(self, cmd, within, **args)

    monkeypatch.setattr(moves.Try, "move", move)
    assert lab.refused("sim_run_model", model=MODEL, seconds=1) == assisted.STOPPED
    assert not client.asked


def test_the_arm_stops_when_nobody_waits_any_more(lab):
    async def leave():
        asked = asyncio.ensure_future(lab.acall("sim_pick_place"))
        await lab.moving()
        asked.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asked

    lab.planner.seconds = 6.0
    asyncio.run(leave())
    lab.rig.until(lambda s: s.assistant.moving is None)
    snap = lab.runtime.snapshot()
    assert snap.state is State.IDLE and snap.assistant.message == assisted.GONE
    lab.planner.seconds = 1.0
    assert lab.result("sim_pick_place")["ended"] == "done"  # and the next call may move again


def test_whoever_leaves_while_a_way_is_looked_for_leaves_no_process(lab):
    async def leave():
        lab.planner.wait.clear()
        asked = asyncio.ensure_future(lab.acall("sim_pick_place"))
        while not lab.planner.asked:
            await asyncio.sleep(0.02)
        asked.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asked

    asyncio.run(leave())
    assert lab.planner.closed == 1 and lab.planner.given_up()
    time.sleep(0.3)
    assert lab.runtime.snapshot().assistant.call is None


def test_one_movement_at_a_time(lab):
    async def two():
        first = asyncio.ensure_future(lab.acall("sim_pick_place"))
        await asyncio.sleep(0.05)
        second = await lab.acall("sim_home")
        return second, await first

    second, first = asyncio.run(two())
    assert second["error"] == moves.ONE and first["result"]["ended"] == "done"


def test_an_arm_that_does_not_finish_is_stopped(lab, monkeypatch):
    monkeypatch.setattr(moves, "MORE_S", -5.0)
    lab.planner.seconds = 6.0
    assert lab.refused("sim_pick_place") == moves.SLOW
    lab.rig.until(lambda s: s.assistant.moving is None and s.state is State.IDLE)


def test_a_search_that_was_given_up_before_it_began_does_not_begin(monkeypatch):
    """Its thread may get to it only after whoever asked has gone."""
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: pytest.fail("it began"))
    with pytest.raises(Refused):
        moves.PlanCheck().run({}, lambda: True)


@pytest.mark.parametrize("change", ["reset", "teleop", "connection"])
def test_what_happens_after_the_movement_is_not_its_result(lab, monkeypatch, change):
    """The object of a new scene that lies in its place was not put there by this movement."""
    monkeypatch.setattr(moves, "STILL_S", 0.6)
    ended, snapshot = threading.Event(), lab.runtime.snapshot

    def seen():
        snap = snapshot()
        if snap.assistant.ended != "done":
            return snap
        if not ended.is_set():
            ended.set()
            if change == "reset":
                before = lab.worker.follower.scene_resets
                lab.rig.cmd(C.SIM_RESET)
                while lab.worker.follower.scene_resets == before:
                    time.sleep(0.01)
            return snap.model_copy(update={"sim_success": False})
        later = {
            "reset": {},
            "teleop": {"state": State.TELEOP},
            "connection": {"generation": snap.generation + 1},
        }[change]
        return snap.model_copy(update={"sim_success": True, **later})

    monkeypatch.setattr(lab.runtime, "snapshot", seen)
    found = lab.result("sim_pick_place")
    assert found["ended"] == "done" and found["object_in_place"] is None
    assert found["next"] == moves.NOT_KNOWN


def test_a_reset_right_after_an_episode_is_seen_too(lab, monkeypatch):
    """An episode may begin with a reset of its own, so how often it was before says nothing."""
    monkeypatch.setattr(moves, "STILL_S", 0.3)
    make_set(lab.rig.root / "set", [frames(np.linspace(0, 5, 31))], source="real")
    ended, snapshot = threading.Event(), lab.runtime.snapshot

    def seen():
        snap = snapshot()
        if snap.assistant.ended != "done" or snap.assistant.moving is not None:
            return snap
        if snap.replay.ended == "time" and not ended.is_set():
            ended.set()  # a person resets it before the tool can look
            before = lab.worker.follower.scene_resets
            lab.rig.cmd(C.SIM_RESET)
            while lab.worker.follower.scene_resets == before:
                time.sleep(0.01)
        return snap.model_copy(update={"sim_success": ended.is_set()})

    monkeypatch.setattr(lab.runtime, "snapshot", seen)
    found = lab.result("sim_replay", dataset="set", episode=1)
    assert ended.is_set() and found["ended"] == "done"
    assert found["object_in_place"] is None and found["next"] == moves.NOT_KNOWN


def test_where_an_object_ended_up_is_read_once(lab, monkeypatch):
    """Not again after it was checked that nothing else happened."""
    monkeypatch.setattr(moves, "STILL_S", 0.1)
    read, table, file = [], moves.Moves._table, moves._file

    def another_task(now):
        found = file(now)
        return found.model_copy(update={"task": found.task.model_copy(update={"into": "tray"})})

    monkeypatch.setattr(moves, "_file", another_task)

    def count(self):
        read.append(lab.runtime.snapshot().assistant.ended)
        return table(self)

    monkeypatch.setattr(moves.Moves, "_table", count)
    assert lab.result("sim_pick_place", into="bin")["object_in_place"] is False
    assert read.count("done") == 1


@pytest.mark.parametrize("how", ["switched off", "panel closed"])
def test_a_way_that_was_looked_for_under_an_older_permission_is_not_played(lab, how):
    async def both():
        lab.planner.wait.clear()
        asked = asyncio.ensure_future(lab.acall("sim_pick_place"))
        while not lab.planner.asked:
            await asyncio.sleep(0.02)
        if how == "switched off":
            await asyncio.to_thread(lab.rig.cmd, C.ASSISTANT_ALLOW, on=False)
        else:
            lab.worker.set_clients(0)
            lab.worker.set_clients(1)
        await asyncio.to_thread(lab.allow)
        lab.planner.wait.set()
        return await asked

    assert asyncio.run(both())["error"] == assisted.OTHER_GRANT
    snap = lab.runtime.snapshot()
    assert snap.state is State.IDLE and snap.assistant.call is None
    assert lab.result("sim_pick_place")["ended"] == "done"  # what is asked for now goes


def test_the_threads_of_the_panel_stay_free(lab, monkeypatch):
    """However many tools of AI apps wait for something slow."""
    seen = []
    real = moves.anyio.to_thread.run_sync

    async def run_sync(*args, **kwargs):
        seen.append(kwargs.get("limiter"))
        return await real(*args, **kwargs)

    monkeypatch.setattr(moves.anyio.to_thread, "run_sync", run_sync)
    lab.result("sim_scene_now")
    own = [limiter for limiter in seen if limiter is not None]
    assert len(own) == len(seen) and seen


def test_connect_disconnected_simulation(lab):
    assert isinstance(lab.rig.cmd(C.DISCONNECT), Ack)
    lab.allow()
    assert lab.result("sim_connect")["already"] is False
    assert lab.runtime.snapshot().state is State.IDLE
    assert lab.result("sim_connect")["already"] is True


def test_scene_already_selected(lab):
    assert lab.result("sim_use_scene", scene="cube")["already"] is True


def test_bad_scene_keeps_connection(lab):
    assert "cannot be used" in lab.refused("sim_use_scene", scene="missing-scene").lower()
    assert lab.runtime.snapshot().state is State.IDLE


def test_scene_switch_reconnects_under_same_grant(lab):
    before = lab.runtime.snapshot()
    assert lab.result("sim_use_scene", scene="pencil")["already"] is False
    after = lab.runtime.snapshot()
    assert (after.sim_scene, after.state, after.assistant.grant) == (
        "pencil",
        State.IDLE,
        before.assistant.grant,
    )


@pytest.mark.parametrize("step", ["releasing", "starting", "connecting"])
@pytest.mark.parametrize("interrupt", ["stop", "estop", "withdraw", "panel", "gone"])
def test_scene_switch_interrupts_before_next_command(lab, monkeypatch, step, interrupt):
    switch = lab.runtime._switch
    original = switch._step
    sent = []
    send = lab.runtime.submit_for_switch

    def capture(command):
        sent.append(command.type)
        return send(command)

    def change(status, message=None):
        original(status, message)
        if status != step:
            return
        if interrupt == "stop":
            lab.runtime.request_stop("stop").result(5)
        elif interrupt == "estop":
            lab.runtime.request_estop("estop").result(5)
        elif interrupt == "withdraw":
            lab.runtime.submit(moves.Command(type=C.ASSISTANT_ALLOW, args={"on": False})).result(5)
        elif interrupt == "panel":
            lab.runtime.client_gone()
        else:
            lab.runtime.assistant_gone(switch._assistant["assistant"]["call"])

    monkeypatch.setattr(lab.runtime, "submit_for_switch", capture)
    monkeypatch.setattr(switch, "_step", change)
    lab.refused("sim_use_scene", scene="pencil")
    snap = lab.runtime.snapshot()
    assert snap.switch.step == "failed"
    completed = {
        "releasing": [],
        "starting": [C.DISCONNECT],
        "connecting": [C.DISCONNECT, C.SIM_SCENE],
    }
    assert [kind for kind in sent if kind in (C.DISCONNECT, C.SIM_SCENE, C.CONNECT)] == completed[
        step
    ]
    assert snap.sim_scene == ("pencil" if step == "connecting" else "cube")
    assert snap.state is not State.IDLE or step == "releasing"


def own_model(lab, monkeypatch, scene="pencil", downloaded=True):
    client = scripted(lab, monkeypatch)
    monkeypatch.setattr(modelload, "trained", lambda: {MODEL: {"id": MODEL}})
    monkeypatch.setattr(modelload, "here", lambda run: {"cameras": {}} if downloaded else None)
    monkeypatch.setattr(
        modelload,
        "training_scene",
        lambda run, rows: modelload.Learned(scene, True, modelload.PHYSICS),
    )
    return client


def test_run_model_in_own_scene(lab, monkeypatch):
    own_model(lab, monkeypatch)
    result = lab.result("sim_run_model", model=MODEL, scene="own", seconds=1)
    assert result["scene"] == "pencil" and result["scene_changed"] is True
    assert result["what_changed"] == modelload.PHYSICS
    assert result["ended"] == "done" and "gripper_turned" not in result


@pytest.mark.parametrize("scene", ["own", "now"])
def test_a_model_runs_with_the_gripper_turned_as_it_learned(lab, monkeypatch, scene):
    own_model(lab, monkeypatch)
    monkeypatch.setattr(modelload, "gripper_turn", lambda run, rows: 270)
    move, turns = moves.Try.move, []

    async def before(self, kind, within, **args):
        turns.append(
            (kind, lab.runtime.snapshot().sim_gripper_turn, lab.worker.follower.gripper_turn)
        )
        return await move(self, kind, within, **args)

    monkeypatch.setattr(moves.Try, "move", before)
    result = lab.result("sim_run_model", model=MODEL, scene=scene, seconds=1)
    assert result["gripper_turned"] == {"from": 0, "to": 270}
    assert turns and {turn[1:] for turn in turns} == {(270, 270)}  # before the arm moves at all
    again = lab.result("sim_run_model", model=MODEL, scene=scene, seconds=1)
    assert "gripper_turned" not in again


def test_something_in_the_way_of_the_start_pose_is_said(lab, monkeypatch):
    client = own_model(lab, monkeypatch)
    move = moves.Try.move

    async def blocked(self, kind, within, **args):
        if kind == C.POLICY_HOME:  # it ends, but the arm did not get there
            return moves.End("done", None, lab.runtime.snapshot())
        return await move(self, kind, within, **args)

    monkeypatch.setattr(moves.Try, "move", blocked)
    said = lab.refused("sim_run_model", model=MODEL, scene="own", seconds=1)
    assert said == moves.IN_THE_WAY and "sim_reset" in said
    assert not client.asked


def test_the_gripper_is_not_turned_after_a_stop(lab, monkeypatch):
    client = own_model(lab, monkeypatch)
    monkeypatch.setattr(modelload, "gripper_turn", lambda run, rows: 270)
    until = moves.Try.until

    async def stopped(self, ready, seconds, late):
        snap = await until(self, ready, seconds, late)
        if late == "The model takes too long to load.":
            await asyncio.wrap_future(lab.runtime.request_stop("stop"))
        return snap

    monkeypatch.setattr(moves.Try, "until", stopped)
    lab.refused("sim_run_model", model=MODEL, scene="own", seconds=1)
    assert lab.runtime.snapshot().sim_gripper_turn == 0 and not client.asked


@pytest.mark.parametrize("scene,downloaded", [(None, True), ("pencil", False)])
def test_own_scene_unknown_or_not_downloaded_changes_nothing(lab, monkeypatch, scene, downloaded):
    own_model(lab, monkeypatch, scene, downloaded)
    before = lab.runtime.snapshot()
    lab.refused("sim_run_model", model=MODEL, scene="own", seconds=1)
    after = lab.runtime.snapshot()
    assert after.sim_scene == before.sim_scene and after.state is before.state
    assert after.policy.model is None


def test_user_changes_arm_after_scene_switch(lab, monkeypatch):
    client = own_model(lab, monkeypatch)
    original = moves.Moves._switch

    async def change(self, moving, scene):
        result = await original(self, moving, scene)
        reply = await asyncio.wrap_future(lab.runtime.submit(moves.Command(type=C.SIM_RESET)))
        assert isinstance(reply, Ack)
        return result

    monkeypatch.setattr(moves.Moves, "_switch", change)
    assert lab.refused("sim_run_model", model=MODEL, scene="own", seconds=1) == moves.CHANGED
    assert not client.asked


@pytest.mark.parametrize("step", ["load", "home", "run"])
@pytest.mark.parametrize("interrupt", ["stop", "estop", "withdraw", "panel", "cancel"])
def test_own_model_interrupts_before_each_model_step(lab, monkeypatch, step, interrupt):
    client = own_model(lab, monkeypatch)
    sent = []
    submit = lab.runtime.submit_for_switch
    off = moves.Moves._off
    move = moves.Try.move

    def capture(command):
        sent.append(command.type)
        return submit(command)

    async def end():
        if interrupt == "stop":
            await asyncio.wrap_future(lab.runtime.request_stop("stop"))
        elif interrupt == "estop":
            await asyncio.wrap_future(lab.runtime.request_estop("estop"))
        elif interrupt == "withdraw":
            await asyncio.wrap_future(
                lab.runtime.submit(moves.Command(type=C.ASSISTANT_ALLOW, args={"on": False}))
            )
        elif interrupt == "panel":
            lab.runtime.set_clients(0)
            lab.runtime.client_gone()
        else:
            asyncio.current_task().cancel()
            await asyncio.sleep(0)

    async def before_load(self, function, *args):
        if step == "load" and function is modelload.load:
            await end()
        return await off(self, function, *args)

    async def before_move(self, kind, within, **args):
        if (step == "home" and kind == C.POLICY_HOME) or (step == "run" and kind == C.POLICY_START):
            await end()
        return await move(self, kind, within, **args)

    monkeypatch.setattr(lab.runtime, "submit_for_switch", capture)
    monkeypatch.setattr(moves.Moves, "_off", before_load)
    monkeypatch.setattr(moves.Try, "move", before_move)
    if interrupt == "cancel":
        with pytest.raises(asyncio.CancelledError):
            lab.call("sim_run_model", model=MODEL, scene="own", seconds=1)
    else:
        lab.refused("sim_run_model", model=MODEL, scene="own", seconds=1)
    assert C.POLICY_START not in sent
    if step in ("load", "home"):
        assert C.POLICY_HOME not in sent
    if step == "load":
        assert lab.runtime.snapshot().policy.model is None
    assert not client.asked


def test_external_app_uses_same_permission_to_connect_and_switch(lab):
    from fastapi.testclient import TestClient

    from armlab.web.app import create_app
    from armlab.web.sessions import PanelSessions
    from tests.test_panel_sessions import ORIGIN, issue, socket_for, tab, wait_role
    from tests.test_web_assistant import call, key

    sessions = PanelSessions()
    app = create_app(lab.runtime, sessions=sessions, jobs=lab.jobs)
    with TestClient(app, base_url=ORIGIN) as panel, TestClient(app, base_url=ORIGIN) as external:
        panel.headers.update(headers := tab(panel, issue(panel, sessions)))
        with socket_for(panel, headers) as socket:
            assert panel.post("/api/session/take").status_code == 200
            wait_role(socket, True)
            token = key(panel, access="act")
            lab.rig.cmd(C.DISCONNECT)
            assert app.state.assistant._permission_is_missing(
                app.state.assistant.registry.tools["sim_connect"]
            )
            assert not call(external, token, "sim_connect").json()["ok"]
            lab.allow()
            assert not app.state.assistant._permission_is_missing(
                app.state.assistant.registry.tools["sim_connect"]
            )
            assert call(external, token, "sim_connect").json()["ok"]
            result = call(external, token, "sim_use_scene", {"scene": "pencil"}).json()
            assert result["ok"] and result["result"]["scene"] == "pencil"
            assert lab.runtime.snapshot().state is State.IDLE


def test_scene_that_breaks_after_initial_check_keeps_the_old_connection(lab, monkeypatch):
    from armlab.sim.scenestore import SceneStore

    store = SceneStore()
    store.copy("cube", "custom")
    switch = lab.runtime._switch
    original = switch._run

    def corrupt(*args):
        store.file("custom").write_text("bad: [", encoding="utf-8")
        original(*args)

    monkeypatch.setattr(switch, "_run", corrupt)
    lab.refused("sim_use_scene", scene="custom")
    snap = lab.runtime.snapshot()
    assert (snap.state, snap.sim_scene) == (State.IDLE, "cube")


def test_scene_check_that_is_cancelled_never_starts_the_switch(lab, monkeypatch):
    from armlab.sim.scenestore import SceneStore

    entered, leave, done = threading.Event(), threading.Event(), threading.Event()
    get = SceneStore.get
    start = lab.runtime._switch.start

    def slow(store, scene):
        entered.set()
        assert leave.wait(5)
        return get(store, scene)

    def capture(*args, **kwargs):
        try:
            return start(*args, **kwargs)
        finally:
            done.set()

    monkeypatch.setattr(SceneStore, "get", slow)
    monkeypatch.setattr(lab.runtime._switch, "start", capture)

    async def cancel():
        task = asyncio.create_task(lab.acall("sim_use_scene", scene="pencil"))
        while not entered.is_set():
            await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        leave.set()
        assert await asyncio.to_thread(done.wait, 5)

    asyncio.run(cancel())
    snap = lab.runtime.snapshot()
    assert snap.switch is None and snap.state is State.IDLE and snap.sim_scene == "cube"


def test_person_command_during_scene_check_invalidates_the_request(lab, monkeypatch):
    from armlab.sim.scenestore import SceneStore

    entered, leave = threading.Event(), threading.Event()
    get = SceneStore.get

    def slow(store, scene):
        entered.set()
        assert leave.wait(5)
        return get(store, scene)

    monkeypatch.setattr(SceneStore, "get", slow)

    async def both():
        task = asyncio.create_task(lab.acall("sim_use_scene", scene="pencil"))
        while not entered.is_set():
            await asyncio.sleep(0.01)
        reply = await asyncio.wrap_future(lab.runtime.submit(moves.Command(type=C.SIM_RESET)))
        assert isinstance(reply, Ack)
        leave.set()
        return await task

    assert asyncio.run(both())["error"] == moves.CHANGED
    snap = lab.runtime.snapshot()
    assert (snap.state, snap.sim_scene) == (State.IDLE, "cube")


def test_stop_cooldown_applies_to_scene_changes(lab):
    lab.runtime.request_stop("stop").result(5)
    assert lab.refused("sim_use_scene", scene="pencil") == assisted.ASK_FIRST
    assert lab.runtime.snapshot().state is State.IDLE


def test_person_connect_does_not_keep_the_previous_grant(lab):
    assert isinstance(lab.rig.cmd(C.DISCONNECT), Ack)
    lab.allow()
    assert isinstance(lab.rig.cmd(C.CONNECT), Ack)
    assert not lab.runtime.snapshot().assistant.allowed


def test_stop_arriving_after_switch_check_never_reaches_worker(lab, monkeypatch):
    send = lab.runtime.submit_for_switch
    submit = lab.worker.submit
    received = []

    def during(command):
        if command.type == C.SIM_SCENE:
            # The runtime counted the person's Stop, but the switch lock still holds it
            # before its cancel and fast-worker request.
            with lab.runtime._lock:
                lab.runtime._person_stops += 1
        return send(command)

    def capture(command):
        received.append(command.type)
        return submit(command)

    monkeypatch.setattr(lab.runtime, "submit_for_switch", during)
    monkeypatch.setattr(lab.worker, "submit", capture)
    lab.refused("sim_use_scene", scene="pencil")
    assert C.SIM_SCENE not in received and C.CONNECT not in received
    assert lab.runtime.snapshot().sim_scene == "cube"


def test_cancel_while_model_is_loading_closes_the_unpublished_model(lab, monkeypatch):
    entered, leave = threading.Event(), threading.Event()
    client = ScriptedModel()

    def loading(*args):
        entered.set()
        assert leave.wait(5)
        return RunnableModel(
            id=MODEL, name="me/model", fps=30, start=START, client=client, calibration=None
        )

    monkeypatch.setattr(modelload, "trained", lambda: {MODEL: {"id": MODEL, "dataset": "pencil"}})
    monkeypatch.setattr(modelload, "here", lambda run: {"revision": "fixed"})
    monkeypatch.setattr(
        modelload, "training_scene", lambda run, rows: modelload.Learned("pencil", False)
    )
    monkeypatch.setattr(modelload.policymodels, "device_problems", lambda *args: [])
    monkeypatch.setattr(modelload.policymodels, "runnable", loading)

    async def cancel():
        task = asyncio.create_task(lab.acall("sim_run_model", model=MODEL, scene="own", seconds=1))
        while not entered.is_set():
            await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        leave.set()
        deadline = time.monotonic() + 5
        while not client.closed and time.monotonic() < deadline:
            await asyncio.sleep(0.01)

    asyncio.run(cancel())
    assert client.closed and not client.asked
    assert lab.runtime.snapshot().policy.model is None


def test_scene_switch_with_a_connected_physical_leader_refuses_before_release(lab, monkeypatch):
    calls = []
    monkeypatch.setattr(lab.worker.device.teleop, "type", "so101_leader")
    monkeypatch.setattr(lab.worker.leader, "disconnect", lambda **kwargs: calls.append("leader"))
    assert "real leader" in lab.refused("sim_use_scene", scene="pencil")
    snap = lab.runtime.snapshot()
    assert snap.switch is None and snap.state is State.IDLE and snap.sim_scene == "cube"
    assert calls == []


def test_scene_switch_with_missing_physical_leader_never_opens_its_port(lab, monkeypatch):
    assert isinstance(lab.rig.cmd(C.DISCONNECT), Ack)
    calls = []
    monkeypatch.setattr(lab.worker.device.teleop, "type", "so101_leader")
    monkeypatch.setattr(lab.worker, "_not_plugged_in", lambda: ["leader"])
    monkeypatch.setattr(lab.worker.leader, "connect", lambda: calls.append("connect"))
    monkeypatch.setattr(
        lab.worker.leader, "disconnect", lambda **kwargs: calls.append("disconnect")
    )
    assert isinstance(lab.rig.cmd(C.CONNECT), Ack)
    assert lab.runtime.snapshot().leader_missing
    lab.allow()
    assert lab.result("sim_use_scene", scene="pencil")["already"] is False
    snap = lab.runtime.snapshot()
    assert snap.leader_missing and snap.state is State.IDLE and snap.sim_scene == "pencil"
    assert calls == []


def test_the_same_disconnected_scene_connects(lab):
    assert isinstance(lab.rig.cmd(C.DISCONNECT), Ack)
    lab.allow()
    assert lab.result("sim_use_scene", scene="cube")["already"] is False
    assert lab.runtime.snapshot().state is State.IDLE


def test_the_same_scene_reconnects_when_the_saved_revision_changed(lab):
    from armlab.sim.scenestore import SceneStore

    store = SceneStore()
    store.copy("cube", "custom")
    assert lab.result("sim_use_scene", scene="custom")["already"] is False
    before = lab.runtime.snapshot().sim_scene_revision
    changed = store.get("custom").model_copy(update={"title": "Changed title"})
    revision = store.save("custom", changed, before)
    assert lab.result("sim_use_scene", scene="custom")["already"] is False
    assert lab.runtime.snapshot().sim_scene_revision == revision
    assert lab.result("sim_use_scene", scene="custom")["already"] is True


def test_own_scene_rejects_an_incompatible_model_before_switching(lab, monkeypatch):
    own_model(lab, monkeypatch)
    monkeypatch.setattr(
        modelload.policymodels, "device_problems", lambda *args: ["Camera is missing."]
    )
    assert lab.refused("sim_run_model", model=MODEL, scene="own", seconds=1) == "Camera is missing."
    assert lab.runtime.snapshot().sim_scene == "cube"


def test_practice_model_has_no_training_scene(lab):
    assert "training scene is unknown" in lab.refused(
        "sim_run_model", model=modelload.policymodels.PRACTICE, scene="own", seconds=1
    )


def test_temporary_scene_does_not_change_saved_scene_and_can_be_put_back(lab):
    from armlab.assistant.scenes import EXAMPLE
    from armlab.sim.scenestore import SceneStore

    before = SceneStore().list()
    draft = {**EXAMPLE, "title": "Try a lamp"}
    result = lab.result("sim_try_scene", scene=draft)
    assert result["already"] is False
    snap = lab.runtime.snapshot()
    assert snap.sim_scene_trying and snap.sim_scene == "cube" and snap.state is State.IDLE
    assert SceneStore().list() == before
    assert lab.result("sim_try_scene", scene=draft)["already"] is True
    assert lab.result("sim_put_back")["already"] is False
    snap = lab.runtime.snapshot()
    assert not snap.sim_scene_trying and snap.sim_scene == "cube" and snap.state is State.IDLE
    lab.refused("sim_put_back")


def test_person_scene_change_invalidates_put_back(lab):
    lab.result("sim_use_scene", scene="pencil")
    old = lab.runtime.snapshot().sim_scene_undo
    assert old
    lab.runtime.switch_target("sim", None, "cube")
    lab.rig.until(lambda s: lab.runtime.snapshot().switch.step == "done")
    assert lab.runtime.snapshot().sim_scene_undo is None
    lab.refused("sim_put_back")


def test_unchecked_temporary_scene_keeps_connection(lab, monkeypatch):
    from armlab.assistant.scenes import EXAMPLE

    monkeypatch.setattr(
        lab.checker, "run", lambda *args: {"ok": False, "problems": [{"blocking": True}]}
    )
    assert "check" in lab.refused("sim_try_scene", scene=EXAMPLE)
    assert lab.runtime.snapshot().state is State.IDLE
    assert not lab.runtime.snapshot().sim_scene_trying


def test_temporary_scene_requires_card_to_keep_and_saved_scene_is_active(lab):
    from dataclasses import asdict

    from armlab.assistant import scenes
    from armlab.sim.scenestore import SceneStore

    draft = scenes.EXAMPLE
    lab.result("sim_try_scene", scene=draft)
    registry = Registry(scenes.tools(lab.checker, scenes.MadeBy(), lab.runtime))
    args = {"name": "kept", "scene": draft, "keep": True}
    external = asyncio.run(registry.call("scene_save", args, KEY))
    assert not external.reply["ok"]
    panel = Key("panel", "Assistant", "act", 1.0, via="panel")
    outcome = asyncio.run(registry.call("scene_save", args, panel))
    assert outcome.card is not None and outcome.card.kind == "scene_change"
    assert not SceneStore().file("kept").exists()
    card = {**asdict(outcome.card), "tool": "scene_save", "arguments": args}
    approved = asyncio.run(registry.approved(card, "Assistant"))
    assert approved.reply["ok"]
    snap = lab.runtime.snapshot()
    assert snap.sim_scene == "kept" and not snap.sim_scene_trying and snap.state is State.IDLE
    assert SceneStore().file("kept").exists()


def test_temporary_scene_is_not_recorded(lab):
    from armlab.assistant.scenes import EXAMPLE

    lab.result("sim_try_scene", scene=EXAMPLE)
    reply = lab.rig.cmd(
        C.RECORD_START, dataset="trial", task="put", episodes=1, episode_s=1, countdown_s=0
    )
    assert "Keep the scene" in reply.message
    assert not lab.runtime.datasets()


def test_temporary_scene_keeps_restart_settings_and_refuses_exam(lab, tmp_path):
    from armlab.assistant.scenes import EXAMPLE
    from armlab.sim import settings
    from armlab.web import simexam

    path = tmp_path / "sim.json"
    lab.worker._sim_settings_path = path
    settings.save(path, scene="cube")
    before = path.read_bytes()
    lab.result("sim_try_scene", scene=EXAMPLE)
    assert path.read_bytes() == before
    with pytest.raises(Refused, match="Keep the scene"):
        simexam.start(lab.runtime, lab.jobs, 0, models=[MODEL], scene="cube")
    lab.worker.shutdown()
    restarted = SimRig(tmp_path / "restarted")
    try:
        restarted.worker._use_saved_scene(settings.load(path)["scene"])
        assert restarted.arm.scene_name == "cube" and not restarted.arm.scene_trying
    finally:
        restarted.worker.shutdown()


@pytest.mark.parametrize("step", ["releasing", "starting", "connecting"])
@pytest.mark.parametrize("why", ["stop", "estop", "withdraw", "panel", "gone"])
def test_try_scene_interrupts_each_switch_step(lab, monkeypatch, step, why):
    from armlab.assistant.scenes import EXAMPLE

    switch = lab.runtime._switch
    original = switch._step

    def change(status, message=None):
        original(status, message)
        if status != step:
            return
        if why == "stop":
            lab.runtime.request_stop("stop").result(5)
        elif why == "estop":
            lab.runtime.request_estop("estop").result(5)
        elif why == "withdraw":
            lab.runtime.submit(moves.Command(type=C.ASSISTANT_ALLOW, args={"on": False})).result(5)
        elif why == "panel":
            lab.runtime.set_clients(0)
            lab.runtime.client_gone()
        else:
            lab.runtime.assistant_gone(switch._assistant["assistant"]["call"])

    monkeypatch.setattr(switch, "_step", change)
    lab.refused("sim_try_scene", scene=EXAMPLE)
    snap = lab.runtime.snapshot()
    assert snap.switch.step == "failed"
    assert snap.sim_scene_trying == (step == "connecting")
    assert snap.state is not State.IDLE or step == "releasing"


def test_temporary_scene_requires_same_mcp_permission(lab):
    from fastapi.testclient import TestClient

    from armlab.assistant.scenes import EXAMPLE
    from armlab.web.app import create_app
    from armlab.web.sessions import PanelSessions
    from tests.test_panel_sessions import ORIGIN, issue, socket_for, tab, wait_role
    from tests.test_web_assistant import call, key

    sessions = PanelSessions()
    app = create_app(lab.runtime, sessions=sessions, jobs=lab.jobs)
    # These tools share the checker used by scene_check. The physical check is exercised in Chrome.
    tool = app.state.assistant.registry.tools["sim_try_scene"]
    tool.run.__self__._checker = lab.checker
    with TestClient(app, base_url=ORIGIN) as panel, TestClient(app, base_url=ORIGIN) as external:
        panel.headers.update(headers := tab(panel, issue(panel, sessions)))
        with socket_for(panel, headers) as socket:
            assert panel.post("/api/session/take").status_code == 200
            wait_role(socket, True)
            token = key(panel, access="act")
            lab.rig.cmd(C.ASSISTANT_ALLOW, on=False)
            assert not call(external, token, "sim_try_scene", {"scene": EXAMPLE}).json()["ok"]
            lab.allow()
            result = call(external, token, "sim_try_scene", {"scene": EXAMPLE}).json()
            assert result["ok"] and lab.runtime.snapshot().sim_scene_trying
            undo = lab.runtime.snapshot().sim_scene_undo
            r_back = panel.post("/api/target", json={"to": "sim", "leave": None, "undo": undo})
            assert r_back.status_code == 202
            sw = r_back.json()["switch"]
            lab.rig.until(
                lambda s: (
                    lab.runtime.snapshot().switch
                    and lab.runtime.snapshot().switch.id == sw
                    and lab.runtime.snapshot().switch.step == "done"
                )
            )
            assert not lab.runtime.snapshot().sim_scene_trying
            assert (
                panel.post(
                    "/api/target", json={"to": "sim", "leave": None, "undo": undo}
                ).status_code
                == 409
            )


def test_stale_keep_card_does_not_save(lab):
    from dataclasses import asdict

    from armlab.assistant import scenes
    from armlab.sim.scenestore import SceneStore

    draft = scenes.EXAMPLE
    lab.result("sim_try_scene", scene=draft)
    registry = Registry(scenes.tools(lab.checker, scenes.MadeBy(), lab.runtime))
    args = {"name": "old", "scene": draft, "keep": True}
    panel = Key("panel", "Assistant", "act", 1.0, via="panel")
    outcome = asyncio.run(registry.call("scene_save", args, panel))
    assert outcome.card is not None
    card = {**asdict(outcome.card), "tool": "scene_save", "arguments": args}
    lab.result("sim_put_back")
    assert not asyncio.run(registry.approved(card, "Assistant")).reply["ok"]
    assert not SceneStore().file("old").exists()


def test_temporary_scene_check_stops_when_the_person_stops(lab, monkeypatch):
    from armlab.assistant.scenes import EXAMPLE

    entered, closed = threading.Event(), threading.Event()

    def check(*args):
        entered.set()
        assert closed.wait(5)
        return {"ok": True, "problems": []}

    monkeypatch.setattr(lab.checker, "run", check)
    monkeypatch.setattr(lab.checker, "close", closed.set, raising=False)

    async def both():
        task = asyncio.create_task(lab.acall("sim_try_scene", scene=EXAMPLE))
        while not entered.is_set():
            await asyncio.sleep(0.01)
        await asyncio.wrap_future(lab.runtime.request_stop("stop"))
        return await asyncio.wait_for(task, 2)

    assert asyncio.run(both())["error"] == assisted.STOPPED
    assert closed.is_set()
    assert lab.runtime.snapshot().state is State.IDLE
    assert not lab.runtime.snapshot().sim_scene_trying


def test_put_back_a_saved_scene_selection_restores_the_previous_scene(lab):
    selected = lab.result("sim_use_scene", scene="pencil")
    assert selected["undo"]
    assert lab.result("sim_put_back")["scene"] == "cube"
    assert lab.runtime.snapshot().sim_scene_undo is None
    lab.refused("sim_put_back")


def test_keep_card_can_replace_the_original_saved_scene(lab):
    from dataclasses import asdict

    from armlab.assistant import scenes
    from armlab.sim import scenefile
    from armlab.sim.scenestore import SceneStore

    store = SceneStore()
    original = scenefile.validate(scenes.EXAMPLE)
    revision = store.save("desk", original, None)
    lab.result("sim_use_scene", scene="desk")
    draft = {**scenes.EXAMPLE, "title": "Changed lighting"}
    lab.result("sim_try_scene", scene=draft)
    registry = Registry(scenes.tools(lab.checker, scenes.MadeBy(), lab.runtime))
    args = {"name": "desk", "scene": draft, "keep": True, "expected": revision}
    panel = Key("panel", "Assistant", "act", 1.0, via="panel")
    outcome = asyncio.run(registry.call("scene_save", args, panel))
    assert outcome.card is not None and outcome.card.title.startswith("Replace")
    assert scenefile.revision(store.get("desk")) == revision
    approved = asyncio.run(
        registry.approved(
            {**asdict(outcome.card), "tool": "scene_save", "arguments": args}, "Assistant"
        )
    )
    assert approved.reply["ok"]
    assert store.get("desk").title == "Changed lighting"
    assert not lab.runtime.snapshot().sim_scene_trying


def test_scene3d_without_revision_never_returns_temporary_table(lab):
    from fastapi.testclient import TestClient

    from armlab.assistant import scenes
    from armlab.sim import scenefile
    from armlab.sim.scenestore import SceneStore
    from armlab.web.app import create_app
    from armlab.web.sessions import PanelSessions
    from tests.test_panel_sessions import ORIGIN, issue, tab

    draft = {
        **scenes.EXAMPLE,
        "title": "Temp wall",
        "objects": [
            *scenes.EXAMPLE["objects"],
            {
                "id": "wall",
                "shape": "box",
                "size": [0.05, 0.05, 0.05],
                "mass": 0.1,
                "fixed": True,
                "start": {"x": 0.25, "y": 0.0, "turn": 0},
            },
        ],
    }
    lab.result("sim_try_scene", scene=draft)
    rev = scenefile.revision(scenefile.validate(draft))
    sessions = PanelSessions()
    app = create_app(lab.runtime, sessions=sessions, jobs=lab.jobs)
    with TestClient(app, base_url=ORIGIN) as panel:
        panel.headers.update(tab(panel, issue(panel, sessions)))
        plain = panel.get("/api/scene3d/cube")
        assert plain.status_code == 200
        assert not any("wall" in s["id"] for s in plain.json()["statics"])
        with_rev = panel.get(f"/api/scene3d/cube?revision={rev}")
        assert with_rev.status_code == 200
        assert any("wall" in s["id"] for s in with_rev.json()["statics"])

        # A saved user scene running normally (not trying) still serves its running version
        lab.result("sim_put_back")
        store = SceneStore()
        saved = scenefile.validate({**scenes.EXAMPLE, "title": "Desk v1"})
        store.save("desk", saved, None)
        lab.result("sim_use_scene", scene="desk")
        rev_v1 = scenefile.revision(saved)
        store.save("desk", scenefile.validate(draft), rev_v1)  # edited on disk while running
        running_desk = panel.get("/api/scene3d/desk")
        assert running_desk.status_code == 200
        assert not any("wall" in s["id"] for s in running_desk.json()["statics"])


def test_free_try_on_temporary_table_cannot_be_noted_even_after_put_back(lab, monkeypatch):
    from fastapi.testclient import TestClient

    from armlab import policymodels
    from armlab.assistant import scenes
    from armlab.web.app import create_app
    from armlab.web.sessions import PanelSessions
    from tests.test_panel_sessions import ORIGIN, issue, socket_for, tab, wait_role

    lab.result("sim_try_scene", scene=scenes.EXAMPLE)
    client = ScriptedModel()
    lab.worker.set_model(RunnableModel(MODEL, "cube-act", 30.0, START, None, client))
    lab.rig.until(lambda s: s.policy.state == "ready")
    assert isinstance(lab.rig.cmd(C.POLICY_HOME, model=MODEL), Ack)
    lab.rig.until(lambda s: s.state is State.IDLE and s.policy.at_start)
    assert isinstance(lab.rig.cmd(C.POLICY_START, model=MODEL, seconds=1.0, look_every_s=1.0), Ack)
    lab.rig.until(lambda s: s.state is State.IDLE and s.policy.attempt is not None)
    attempt = lab.runtime.snapshot().policy.attempt
    assert attempt is not None

    sessions = PanelSessions()
    app = create_app(lab.runtime, sessions=sessions, jobs=lab.jobs)
    with TestClient(app, base_url=ORIGIN) as panel:
        panel.headers.update(headers := tab(panel, issue(panel, sessions)))
        with socket_for(panel, headers) as sock:
            assert panel.post("/api/session/take").status_code == 200
            wait_role(sock, True)
            r1 = panel.post(f"/api/models/{MODEL}/try", json={"attempt": attempt, "worked": True})
            assert r1.status_code == 409
            assert "temporary" in r1.json()["error"].lower()
            # Put the table back, then try noting that same run again -> still refused!
            undo = lab.runtime.snapshot().sim_scene_undo
            r_back = panel.post("/api/target", json={"to": "sim", "leave": None, "undo": undo})
            assert r_back.status_code == 202
            sw = r_back.json()["switch"]
            lab.rig.until(
                lambda s: (
                    lab.runtime.snapshot().switch
                    and lab.runtime.snapshot().switch.id == sw
                    and lab.runtime.snapshot().switch.step == "done"
                )
            )
            assert not lab.runtime.snapshot().sim_scene_trying
            r2 = panel.post(f"/api/models/{MODEL}/try", json={"attempt": attempt, "worked": True})
            assert r2.status_code == 409
            assert policymodels.tries(MODEL) == []


def test_person_put_back_works_in_teleop_and_error(lab):
    from fastapi.testclient import TestClient

    from armlab.assistant import scenes
    from armlab.protocol import FailureHint
    from armlab.web.app import create_app
    from armlab.web.sessions import PanelSessions
    from tests.test_panel_sessions import ORIGIN, issue, socket_for, tab, wait_role

    sessions = PanelSessions()
    app = create_app(lab.runtime, sessions=sessions, jobs=lab.jobs)
    with TestClient(app, base_url=ORIGIN) as panel:
        panel.headers.update(headers := tab(panel, issue(panel, sessions)))
        with socket_for(panel, headers) as sock:
            assert panel.post("/api/session/take").status_code == 200
            wait_role(sock, True)

            # 1. Works in ERROR (recovers from broken temporary scene)
            lab.result("sim_try_scene", scene=scenes.EXAMPLE)
            undo1 = lab.runtime.snapshot().sim_scene_undo
            lab.worker._to_error(FailureHint.SIM_LOST, "sim crashed")
            lab.rig.until(lambda s: s.state is State.ERROR)
            r_err = panel.post("/api/target", json={"to": "sim", "leave": None, "undo": undo1})
            assert r_err.status_code == 202, r_err.text
            sw1 = r_err.json()["switch"]
            lab.rig.until(
                lambda s: (
                    lab.runtime.snapshot().switch
                    and lab.runtime.snapshot().switch.id == sw1
                    and lab.runtime.snapshot().switch.step == "done"
                )
            )
            assert not lab.runtime.snapshot().sim_scene_trying
            assert lab.runtime.snapshot().state is State.IDLE

            # 2. Works in TELEOP (stops teleop first, then restores)
            lab.rig.cmd(C.ASSISTANT_ALLOW, on=True)
            lab.result("sim_try_scene", scene=scenes.EXAMPLE)
            undo2 = lab.runtime.snapshot().sim_scene_undo
            lab.rig.cmd(C.TELEOP_START)
            lab.rig.until(lambda s: s.state is State.TELEOP)
            r_tel = panel.post("/api/target", json={"to": "sim", "leave": None, "undo": undo2})
            assert r_tel.status_code == 202, r_tel.text
            sw2 = r_tel.json()["switch"]
            lab.rig.until(
                lambda s: (
                    lab.runtime.snapshot().switch
                    and lab.runtime.snapshot().switch.id == sw2
                    and lab.runtime.snapshot().switch.step == "done"
                )
            )
            assert not lab.runtime.snapshot().sim_scene_trying
            assert lab.runtime.snapshot().state is State.IDLE


def test_assistant_scene_switch_rejects_failed_check_and_rolls_back_on_connect_error(
    lab, monkeypatch
):
    from armlab.assistant import scenes
    from armlab.sim import scenefile
    from armlab.sim.scenestore import SceneStore

    store = SceneStore()
    bad_scene = scenefile.validate({**scenes.EXAMPLE, "title": "Failed check"})
    bad_rev = store.save("bad-checked", bad_scene, None)
    store.keep_check(
        bad_rev,
        {
            "ok": False,
            "problems": [{"code": "reach", "message": "Out of reach.", "blocking": True}],
        },
    )
    # 1. Saved failed check is refused up front without disconnecting
    err = lab.refused("sim_use_scene", scene="bad-checked")
    assert "check" in err.lower()
    assert lab.runtime.snapshot().state is State.IDLE
    assert lab.runtime.snapshot().sim_scene == "cube"

    # 2. If CONNECT fails on a new scene, previous scene + connection + settings are restored
    good_scene = scenefile.validate({**scenes.EXAMPLE, "title": "Flaky connect"})
    store.save("flaky", good_scene, None)
    orig_connect = lab.worker.follower.connect
    calls = []

    def fail_on_flaky():
        calls.append(lab.worker.follower.scene_name)
        if lab.worker.follower.scene_name == "flaky":
            raise RuntimeError("mujoco boom")
        return orig_connect()

    monkeypatch.setattr(lab.worker.follower, "connect", fail_on_flaky)
    err2 = lab.refused("sim_use_scene", scene="flaky")
    assert "cube" in err2.lower() and ("back" in err2.lower() or "restor" in err2.lower())
    assert lab.runtime.snapshot().sim_scene == "cube"
    assert lab.runtime.snapshot().state is State.IDLE
    assert calls == ["flaky", "cube"]

    # 3. If previous scene ALSO fails during rollback, it tries ONCE (no loop) and reports honestly
    calls.clear()

    def fail_both():
        calls.append(lab.worker.follower.scene_name)
        raise RuntimeError("still broken")

    monkeypatch.setattr(lab.worker.follower, "connect", fail_both)
    err3 = lab.refused("sim_use_scene", scene="flaky")
    assert "still broken" in err3.lower() or "could not" in err3.lower()
    assert calls == ["flaky", "cube"]  # tried rollback once, no infinite retry!

    # 4. Stop/permission withdrawal during rollback stops before reconnecting previous scene
    calls.clear()
    monkeypatch.setattr(lab.worker.follower, "connect", orig_connect)
    lab.rig.cmd(C.SIM_SCENE, scene="cube")
    lab.rig.cmd(C.CONNECT)
    lab.rig.until(lambda s: s.state is State.IDLE)
    lab.rig.cmd(C.ASSISTANT_ALLOW, on=True)

    def fail_then_withdraw():
        calls.append(lab.worker.follower.scene_name)
        if lab.worker.follower.scene_name == "flaky":
            lab.worker._assisted.withdraw()
            raise RuntimeError("mujoco boom")
        return orig_connect()

    monkeypatch.setattr(lab.worker.follower, "connect", fail_then_withdraw)
    err4 = lab.refused("sim_use_scene", scene="flaky")
    assert "disconnected" in err4.lower() or "stop" in err4.lower() or "permission" in err4.lower()
    assert calls == ["flaky"]  # rollback did NOT reconnect after permission withdrawal!
    assert lab.runtime.snapshot().state is not State.IDLE


def test_sim_run_model_scene_now_does_not_ask_permission_when_disconnected(monkeypatch):
    from armlab.protocol import StatusSnapshot
    from armlab.web import assistant

    rt = AgentRuntime(FakeWorker())
    monkeypatch.setattr(
        rt, "snapshot", lambda: StatusSnapshot(sim=True, mode="run", state=State.DISCONNECTED)
    )
    here = assistant.Assistant(rt, JobManager())
    tool = here.registry.tools["sim_run_model"]
    assert here._permission_is_missing(tool, {"model": MODEL}) is False
    assert here._permission_is_missing(tool, {"model": MODEL, "scene": "now"}) is False
    assert here._permission_is_missing(tool, {"model": MODEL, "scene": "own"}) is True


@pytest.mark.parametrize("before", ["leaderless", "disconnected", "error", "connected"])
def test_panel_undo_preserves_whether_the_physical_leader_was_connected(lab, monkeypatch, before):
    assert isinstance(lab.rig.cmd(C.DISCONNECT), Ack)
    monkeypatch.setattr(lab.worker.device.teleop, "type", "so101_leader")
    calls = []
    original = lab.worker.leader.connect  # the leader of SimRig is a mock

    def connect():
        calls.append("connect")
        return original()

    monkeypatch.setattr(lab.worker.leader, "connect", connect)
    monkeypatch.setattr(lab.worker, "_not_plugged_in", lambda: [])
    lab.allow()
    lab.result("sim_use_scene", scene="pencil")
    assert lab.runtime.snapshot().leader_missing and not calls
    if before == "disconnected":
        assert isinstance(lab.rig.cmd(C.DISCONNECT), Ack)
    elif before == "error":
        assert isinstance(lab.rig.cmd(C.SIM_LEADER), Ack)
        lab.worker._to_error(FailureHint.SIM_LOST, "sim stopped")
        lab.rig.until(lambda s: s.state is State.ERROR)
    elif before == "connected":
        assert isinstance(lab.rig.cmd(C.SIM_LEADER), Ack)
        assert not lab.runtime.snapshot().leader_missing
    calls.clear()
    snap = lab.runtime.snapshot()
    lab.runtime.switch_target("sim", None, undo=snap.sim_scene_undo)
    lab.runtime._switch.join(10)
    snap = lab.runtime.snapshot()
    assert snap.switch.step == "done" and snap.state is State.IDLE
    assert snap.sim_scene == "cube"
    assert calls == (["connect"] if before == "connected" else [])
    assert snap.leader_missing == (before != "connected")


@pytest.mark.parametrize("change", ["edit", "delete"])
def test_failed_scene_connect_restores_the_running_revision(lab, monkeypatch, change):
    from armlab.sim.scenestore import SceneStore

    store = SceneStore()
    store.copy("cube", "custom")
    store.copy("pencil", "broken")
    lab.result("sim_use_scene", scene="custom")
    old = lab.runtime.snapshot().sim_scene_revision
    if change == "edit":
        store.save("custom", store.get("custom").model_copy(update={"title": "Changed"}), old)
    else:
        store.file("custom").unlink()
    original = lab.worker.follower.connect

    def fail():
        if lab.worker.follower.scene_name == "broken":
            raise RuntimeError("new scene failed")
        return original()

    monkeypatch.setattr(lab.worker.follower, "connect", fail)
    assert "is back" in lab.refused("sim_use_scene", scene="broken")
    snap = lab.runtime.snapshot()
    assert snap.state is State.IDLE and snap.sim_scene == "custom"
    assert snap.sim_scene_revision == old and not snap.sim_scene_trying
    assert (store.file("custom").exists()) == (change == "edit")
    if change == "edit":
        assert store.get("custom").title == "Changed"


@pytest.mark.parametrize("old", ["cube", "pencil", "temporary"])
def test_restore_reconnects_old_scene_even_when_settings_cannot_be_saved(
    lab, monkeypatch, tmp_path, old
):
    from armlab.assistant.scenes import EXAMPLE
    from armlab.sim import settings
    from armlab.sim.scenestore import SceneStore

    store = SceneStore()
    store.copy("pencil", "broken")
    path = tmp_path / "sim.json"
    lab.worker._sim_settings_path = path
    settings.save(path, scene="cube")
    if old == "pencil":
        lab.result("sim_use_scene", scene="pencil")
    elif old == "temporary":
        lab.result("sim_try_scene", scene=EXAMPLE)
    before = lab.runtime.snapshot()
    original_connect, original_save = lab.worker.follower.connect, settings.save

    def fail_connect():
        if lab.worker.follower.scene_name == "broken":
            raise RuntimeError("new scene failed")
        return original_connect()

    def fail_save(path, **changes):
        if changes.get("scene") == before.sim_scene:
            raise OSError("disk failure")
        return original_save(path, **changes)

    monkeypatch.setattr(lab.worker.follower, "connect", fail_connect)
    monkeypatch.setattr(settings, "save", fail_save)
    error = lab.refused("sim_use_scene", scene="broken")
    snap = lab.runtime.snapshot()
    assert snap.state is State.IDLE and snap.sim_scene == before.sim_scene
    assert snap.sim_scene_revision == before.sim_scene_revision
    assert snap.sim_scene_trying == before.sim_scene_trying
    assert (snap.sim_scene_previous, snap.sim_scene_undo) == (
        before.sim_scene_previous,
        before.sim_scene_undo,
    )
    assert settings.load(path)["scene"] == "broken"
    assert "disk failure" in error and "next" in error.lower() and "broken" in error


def test_panel_undo_does_not_reconnect_leader_if_arm_fails_before_release(lab, monkeypatch):
    assert isinstance(lab.rig.cmd(C.DISCONNECT), Ack)
    monkeypatch.setattr(lab.worker.device.teleop, "type", "so101_leader")
    monkeypatch.setattr(lab.worker, "_not_plugged_in", lambda: [])
    lab.allow()
    lab.result("sim_use_scene", scene="pencil")
    assert isinstance(lab.rig.cmd(C.SIM_LEADER), Ack)
    calls = []
    original_connect = lab.worker.leader.connect

    def connect():
        calls.append("connect")
        return original_connect()

    original_step = lab.runtime._switch._step

    def step(name, message=None):
        original_step(name, message)
        if name == "releasing":
            lab.worker._to_error(FailureHint.SIM_LOST, "sim stopped just before release")
            lab.rig.until(lambda s: s.state is State.ERROR)

    monkeypatch.setattr(lab.worker.leader, "connect", connect)
    monkeypatch.setattr(lab.runtime._switch, "_step", step)
    lab.runtime.switch_target("sim", None, undo=lab.runtime.snapshot().sim_scene_undo)
    lab.runtime._switch.join(10)
    snap = lab.runtime.snapshot()
    assert snap.switch.step == "done" and snap.state is State.IDLE
    assert snap.leader_missing and not calls
