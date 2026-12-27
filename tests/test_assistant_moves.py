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
from armlab.protocol import Ack, State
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
        tools = [
            *moves.tools(self.runtime, self.jobs, self.planner),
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
    made.worker.set_clients(1)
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

    def load(runtime, jobs, run_id):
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
