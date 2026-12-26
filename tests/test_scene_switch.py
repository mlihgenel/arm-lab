"""Changing the scene of a connected simulated arm in one request (POST /api/target, scene)."""

from __future__ import annotations

import threading
import time

import pytest
from fastapi.testclient import TestClient

from armlab.agent import switch as switching
from armlab.agent.runtime import RuntimeConflict
from armlab.paths import scenes_dir
from armlab.protocol import Ack, CommandType, State
from armlab.web.app import create_app
from armlab.web.sessions import PanelSessions
from tests.test_panel_sessions import ORIGIN, issue, socket_for, tab, wait_role
from tests.test_sim_switch import env_dirs  # noqa: F401
from tests.test_target_switch import MOVES, Bench


class Table(Bench):
    """The mock arm of the simulation has a table; ``on_table``: the scenes it connected with."""

    refuse = False  # the scene file breaks after the check

    def build(self, entry):
        worker = super().build(entry)
        if getattr(self, "runtime", None) is None or not self.runtime.sim:
            return worker
        follower, connect = worker.follower, worker.follower.connect
        self.on_table: list[str] = []
        follower.scene_name = "cube"

        def set_scene(name):
            assert self.state is State.DISCONNECTED  # as the simulation demands
            if self.refuse:
                raise ValueError("line 3: broken")
            follower.scene_name = name

        def connected(*args, **kwargs):
            self.on_table.append(follower.scene_name)
            return connect(*args, **kwargs)

        follower.set_scene, follower.connect = set_scene, connected
        return worker


@pytest.fixture
def table(env_dirs, monkeypatch):  # noqa: F811
    made = Table(env_dirs, monkeypatch)
    made.runtime.switch_target("sim", None)
    assert made.end().step == "done"
    made.sent.clear()
    made.steps.clear()
    yield made
    made.runtime.shutdown()


def kinds(bench):
    return [kind for _, kind in bench.sent]


def test_a_connected_arm_gets_another_scene_and_connects_again(table):
    table.runtime.switch_target("sim", None, "pencil")
    end = table.end()
    assert (end.step, end.scene) == ("done", "pencil")
    assert table.steps == ["releasing", "starting", "connecting", "done"]
    assert kinds(table) == ["disconnect", "sim_scene", "connect"]
    assert table.on_table == ["cube", "pencil"]
    assert table.state is State.IDLE


def test_the_same_scene_is_loaded_again(table):
    """A new version of it was saved."""
    table.runtime.switch_target("sim", None, "cube")
    assert table.end().step == "done"
    assert table.on_table == ["cube", "cube"]


def test_teleop_stops_first_and_does_not_start_again(table):
    table.teleop()
    table.sent.clear()
    table.runtime.switch_target("sim", None, "pencil")
    assert table.end().step == "done"
    assert table.steps[0] == "stopping"
    assert table.state is State.IDLE
    assert "teleop_start" not in kinds(table)


def test_the_scene_is_read_before_the_arm_lets_go(table):
    scenes_dir().mkdir(parents=True, exist_ok=True)
    (scenes_dir() / "broken.yaml").write_text("version: 1\n", "utf-8")
    for name in ("gone", "broken", "../cube", ""):
        with pytest.raises(RuntimeConflict) as caught:
            table.runtime.switch_target("sim", None, name)
        assert caught.value.code == "scene"
    assert table.sent == []
    assert table.state is State.IDLE


def test_the_real_arm_has_no_scene(env_dirs, monkeypatch):  # noqa: F811
    bench = Table(env_dirs, monkeypatch)
    try:
        bench.connect()
        bench.sent.clear()
        for to in ("sim", "real"):
            with pytest.raises(RuntimeConflict) as caught:
                bench.runtime.switch_target(to, "release", "pencil")
            assert caught.value.code == "unavailable"
        assert bench.sent == []
        assert bench.state is State.IDLE
    finally:
        bench.runtime.shutdown()


def test_the_simulated_arm_is_not_made_real_by_a_scene(table):
    with pytest.raises(RuntimeConflict):
        table.runtime.switch_target("real", None, "pencil")
    assert table.runtime.sim and table.state is State.IDLE


def test_a_device_without_a_real_arm_changes_its_scene_too(table, monkeypatch):
    with monkeypatch.context() as patch:  # the shutdown stops only what it manages
        patch.setattr(table.runtime, "_inherent_sim", True)
        patch.setattr(table.runtime, "_managed", False)
        table.runtime.switch_target("sim", None, "pencil")
        assert table.end().step == "done"


@pytest.mark.parametrize("state", [State.RECORDING, State.POLICY, State.REPLAY, State.ESTOP])
def test_not_while_something_runs(table, monkeypatch, state):
    snapshot = table.runtime.snapshot
    monkeypatch.setattr(
        table.runtime, "snapshot", lambda: snapshot().model_copy(update={"state": state})
    )
    with pytest.raises(RuntimeConflict) as caught:
        table.runtime.switch_target("sim", None, "pencil")
    assert caught.value.code == "locked"
    assert table.sent == []


def test_a_scene_that_breaks_meanwhile_leaves_the_arm_disconnected_and_says_why(table):
    table.refuse = True
    table.runtime._worker._warning = "A camera is slow."  # about something else
    table.runtime.switch_target("sim", None, "pencil")
    end = table.end()
    assert end.step == "failed"
    assert "line 3: broken" in end.message
    assert table.state is State.DISCONNECTED
    assert "connect" not in kinds(table)


@pytest.mark.parametrize(
    ("step", "says"),
    [
        ("stopping", "The scene was not changed."),
        ("releasing", "The scene was not changed."),
        ("starting", "The scene was not changed."),
        ("connecting", "The scene is chosen, but the simulation is not connected."),
    ],
)
@pytest.mark.parametrize("kind", ["estop", "stop"])
def test_estop_and_stop_at_every_step(table, monkeypatch, step, says, kind):
    table.teleop()
    noted = switching.TargetSwitch._step
    pressed = threading.Event()
    after: list[int] = []

    def press(one, now, *args):
        noted(one, now, *args)
        if now == step and not pressed.is_set():
            pressed.set()
            ask = table.runtime.request_estop if kind == "estop" else table.runtime.request_stop
            assert isinstance(ask("x").result(5), Ack)
            after.append(len(table.sent))

    monkeypatch.setattr(switching.TargetSwitch, "_step", press)
    table.runtime.switch_target("sim", None, "pencil")
    end = table.end()
    assert end.step == "failed"
    assert end.message.endswith(says)
    time.sleep(0.2)
    assert not [sent for sent in kinds(table)[after[0] :] if sent in MOVES]
    assert table.state not in (State.TELEOP, State.CONNECTING)


def test_what_an_earlier_change_did_is_forgotten(table, monkeypatch):
    table.runtime.switch_target("sim", None, "pencil")
    assert table.end().step == "done"
    noted = switching.TargetSwitch._step

    def press(one, now, *args):
        noted(one, now, *args)
        if now == "releasing":
            table.runtime.request_stop("x").result(5)

    monkeypatch.setattr(switching.TargetSwitch, "_step", press)
    table.runtime.switch_target("sim", None, "cube")
    assert table.end().message.endswith("The scene was not changed.")


def test_other_commands_wait(table):
    table.runtime.switch_target("sim", None, "pencil")
    refused = table.cmd(CommandType.SIM_SCENE, scene="cube")
    assert not isinstance(refused, Ack)
    assert table.end().step == "done"
    assert table.on_table[-1] == "pencil"


def test_the_route(table):
    sessions = PanelSessions()
    app = create_app(table.runtime, sessions=sessions)
    with TestClient(app, base_url=ORIGIN) as client:
        operator, viewer = tab(client, issue(client, sessions)), tab(client)
        with socket_for(client, operator) as ws, socket_for(client, viewer):
            assert client.post("/api/session/take", headers=operator).is_success
            wait_role(ws, True)

            def post(scene, headers=operator):
                body = {"to": "sim", "leave": None, "scene": scene}
                return client.post("/api/target", headers=headers, json=body)

            assert post("pencil", viewer).status_code == 403
            for scene in (None, 3, ["cube"]):
                assert post(scene).status_code == 400
            missing = post("gone")
            assert missing.status_code == 409 and missing.json()["code"] == "scene"
            answer = post("pencil")
            assert answer.status_code == 202
            assert answer.json()["switch"] == table.switch.id
            assert table.end().scene == "pencil"
