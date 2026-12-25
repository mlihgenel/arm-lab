"""Going from the real arm to the simulated one, and back, in one request (POST /api/target)."""

from __future__ import annotations

import concurrent.futures
import threading
import time

import pytest
from fastapi.testclient import TestClient

from armlab import config
from armlab.agent import switch as switching
from armlab.agent.runtime import AgentRuntime, RuntimeConflict
from armlab.config import SIM_INSTALL, SafetyConfig, selected_device
from armlab.hw.factory import build_backends
from armlab.protocol import Ack, Command, CommandType, ErrorMsg, State
from armlab.web.app import create_app
from armlab.web.sessions import PanelSessions
from armlab.worker import Worker
from tests.test_panel_sessions import ORIGIN, issue, socket_for, tab, wait_role
from tests.test_sim_switch import _write_mock_device, env_dirs  # noqa: F401

SAFETY = SafetyConfig(approach_speed=200, approach_max_s=0.3, rest_speed=200, rest_max_s=0.3)
MOVES = {"park", "teleop_start", "rest_go", "policy_start", "connect"}


def until(what, seconds: float = 8.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if found := what():
            return found
        time.sleep(0.005)
    raise AssertionError("it did not happen in time")


class Bench:
    """A runtime with mock arms for both targets; every command its workers get is written down."""

    def __init__(self, tmp_path, monkeypatch, safety: SafetyConfig = SAFETY):
        self.sent: list[tuple[bool, str]] = []  # (simulated, command)
        self.steps: list[str] = []
        self.entry = _write_mock_device()
        self.rest = tmp_path / "rest.json"
        monkeypatch.setattr(config, "sim_available", lambda: True)
        self.runtime = AgentRuntime(entry=self.entry, safety=safety, build=self.build)
        self.runtime._worker = self.build(self.entry)
        self.runtime.start()
        real = switching.TargetSwitch._step

        def noted(one, step, *args):
            self.steps.append(step)
            return real(one, step, *args)

        monkeypatch.setattr(switching.TargetSwitch, "_step", noted)

    def build(self, entry):
        sim = getattr(self, "runtime", None) is not None and self.runtime.sim
        device = selected_device(entry.path, sim=False)
        follower, leader, camera = build_backends(device, frozenset())
        worker = Worker(device, SAFETY, follower, leader, camera, rest_path=self.rest)
        submit = worker.submit

        def noted(cmd):
            self.sent.append((sim, cmd.type.value))
            return submit(cmd)

        worker.submit = noted
        return worker

    @property
    def state(self) -> State:
        return self.runtime.snapshot().state

    @property
    def switch(self):
        return self.runtime.snapshot().switch

    def cmd(self, kind: CommandType, **args):
        return self.runtime.submit(Command(type=kind, args=args)).result(5)

    def connect(self, *, rest: bool = True):
        assert isinstance(self.cmd(CommandType.CONNECT), Ack)
        if rest:
            assert isinstance(self.cmd(CommandType.REST_SAVE), Ack)

    def teleop(self):
        assert isinstance(self.cmd(CommandType.TELEOP_START), Ack)
        until(lambda: self.runtime.snapshot().job.phase == "follow")

    def end(self):
        found = until(lambda: self.switch if self.switch.step in ("done", "failed") else None)
        self.sent_at_end = list(self.sent)
        return found


@pytest.fixture
def bench(env_dirs, monkeypatch):  # noqa: F811
    made = Bench(env_dirs, monkeypatch)
    yield made
    made.runtime.shutdown()


def test_real_to_sim_parks_lets_go_switches_and_connects(bench):
    bench.connect()
    bench.sent.clear()
    bench.runtime.switch_target("sim", "rest")
    assert bench.end().step == "done"
    assert bench.steps == ["parking", "releasing", "starting", "connecting", "done"]
    assert bench.sent == [(False, "park"), (True, "connect")]
    assert bench.runtime.sim is True and bench.state is State.IDLE


def test_sim_to_real_never_connects(bench):
    bench.runtime.set_sim(True)
    bench.connect(rest=False)
    bench.sent.clear()
    bench.runtime.switch_target("real", None)
    assert bench.end().step == "done"
    time.sleep(0.2)
    assert bench.runtime.sim is False and bench.state is State.DISCONNECTED
    assert bench.sent == [(True, "disconnect")]


def test_a_disconnected_arm_switches_at_once(bench):
    bench.runtime.switch_target("sim", None)
    assert bench.end().step == "done"
    assert bench.steps == ["releasing", "starting", "connecting", "done"]
    assert bench.sent == [(True, "connect")]


def test_teleop_stops_before_parking(bench):
    bench.connect()
    bench.teleop()
    bench.runtime.switch_target("sim", "rest")
    assert bench.end().step == "done"
    assert bench.steps[:2] == ["stopping", "parking"]


def test_everything_is_checked_before_the_arm_moves(bench, monkeypatch):
    bench.connect()
    bench.sent.clear()

    def refused(match, code="unavailable"):
        with pytest.raises(RuntimeConflict, match=match) as caught:
            bench.runtime.switch_target("sim", "rest")
        assert caught.value.code == code

    with monkeypatch.context() as patch:
        patch.setattr(config, "sim_available", lambda: False)
        refused(SIM_INSTALL[:20])
    with monkeypatch.context() as patch:
        patch.setattr(bench.runtime.jobs, "is_idle", lambda: False)
        refused("running jobs", "busy")
    with monkeypatch.context() as patch:

        def broken(path, *, sim):
            raise ValueError("cameras: field required")

        patch.setattr("armlab.agent.switch.selected_device", broken)
        refused("field required")
    assert bench.sent == [] and bench.state is State.IDLE and bench.switch is None


def test_without_a_rest_pose_it_asks(bench):
    bench.connect(rest=False)
    for leave, code in ((None, "needs_choice"), ("rest", "needs_rest")):
        with pytest.raises(RuntimeConflict) as caught:
            bench.runtime.switch_target("sim", leave)
        assert caught.value.code == code
    bench.runtime.switch_target("sim", "release")
    assert bench.end().step == "done"
    assert "park" not in [kind for _, kind in bench.sent]


@pytest.mark.parametrize("state", ["RECORDING", "RESETTING", "SAVING", "POLICY", "REPLAY"])
def test_refused_while_something_runs(bench, monkeypatch, state):
    bench.connect()
    snapshot = bench.runtime._worker.snapshot
    monkeypatch.setattr(
        bench.runtime._worker,
        "snapshot",
        lambda: snapshot().model_copy(update={"state": State(state)}),
    )
    with pytest.raises(RuntimeConflict) as caught:
        bench.runtime.switch_target("sim", "rest")
    assert caught.value.code == "locked"


def test_refused_while_locked_and_after_a_problem_only_a_release(bench, monkeypatch):
    bench.connect()
    assert isinstance(bench.runtime.request_estop("e").result(5), Ack)
    with pytest.raises(RuntimeConflict, match="Unlock") as caught:
        bench.runtime.switch_target("sim", "release")
    assert caught.value.code == "locked"
    assert isinstance(bench.cmd(CommandType.ESTOP_RESET), Ack)
    snapshot = bench.runtime._worker.snapshot
    monkeypatch.setattr(
        bench.runtime._worker,
        "snapshot",
        lambda: snapshot().model_copy(update={"state": State.ERROR}),
    )
    with pytest.raises(RuntimeConflict) as caught:
        bench.runtime.switch_target("sim", "rest")
    assert caught.value.code == "needs_rest"


@pytest.mark.parametrize("step", ["stopping", "parking", "releasing", "starting", "connecting"])
@pytest.mark.parametrize("kind", ["estop", "stop"])
def test_estop_and_stop_at_every_step(bench, monkeypatch, step, kind):
    """Whatever the step: the switch ends, and nothing moves or connects after the answer."""
    bench.connect()
    bench.teleop()
    noted = switching.TargetSwitch._step
    pressed = threading.Event()
    after: list[int] = []

    def press(one, now, *args):
        answer = noted(one, now, *args)
        if now == step and not pressed.is_set():
            pressed.set()
            request = bench.runtime.request_estop if kind == "estop" else bench.runtime.request_stop
            assert isinstance(request("x").result(5), Ack)
            after.append(len(bench.sent))
        return answer

    monkeypatch.setattr(switching.TargetSwitch, "_step", press)
    bench.runtime.switch_target("sim", "rest")
    assert bench.end().step == "failed"
    time.sleep(0.3)
    assert not [sent for _, sent in bench.sent[after[0] :] if sent in MOVES]
    assert bench.state not in (State.PARKING, State.TELEOP, State.CONNECTING)


def test_a_stop_takes_back_a_park_that_still_waits(bench, monkeypatch):
    """The worker answers a stop before the commands in its queue: that park would move the arm
    after the person was told that it stopped."""
    bench.connect()
    worker = bench.runtime._worker
    held, queued = worker._drain, threading.Event()
    monkeypatch.setattr(worker, "_drain", lambda: None if not queued.is_set() else held())
    bench.runtime.switch_target("sim", "rest")
    until(lambda: (False, "park") in bench.sent)
    stop = bench.runtime.request_stop("x")
    queued.set()
    assert isinstance(stop.result(5), Ack)
    assert bench.end().step == "failed"
    time.sleep(0.2)
    assert bench.state is State.IDLE and bench.runtime.sim is False


def test_a_closed_tab_stops_the_switch(env_dirs, monkeypatch):  # noqa: F811
    slow = Bench(env_dirs, monkeypatch)
    try:
        slow.connect()
        slow.teleop()
        until(lambda: slow.runtime._worker._phase == "follow")
        started = threading.Event()
        noted = switching.TargetSwitch._step

        def step(one, now, *args):
            noted(one, now, *args)
            if now == "parking":
                started.set()

        monkeypatch.setattr(switching.TargetSwitch, "_step", step)
        slow.runtime.switch_target("sim", "rest")
        assert started.wait(5)
        slow.runtime.client_gone()
        assert slow.end().step == "failed"
        time.sleep(0.3)
        assert slow.state is State.IDLE and slow.runtime.sim is False
    finally:
        slow.runtime.shutdown()


def test_a_failed_start_restores_the_real_profile_disconnected(bench, monkeypatch):
    bench.connect()
    build = bench.runtime._build

    def broken(entry):
        if bench.runtime.sim:
            raise RuntimeError("boom")
        return build(entry)

    monkeypatch.setattr(bench.runtime, "_build", broken)
    bench.runtime.switch_target("sim", "rest")
    ended = bench.end()
    assert ended.step == "failed" and "boom" in ended.message
    assert bench.runtime.sim is False and bench.state is State.DISCONNECTED


def test_two_requests_make_one_switch_and_other_commands_wait(bench):
    bench.connect()
    bench.teleop()
    bench.runtime.switch_target("sim", "rest")
    with pytest.raises(RuntimeConflict) as caught:
        bench.runtime.switch_target("sim", "rest")
    assert caught.value.code == "busy"
    refused = bench.cmd(CommandType.TELEOP_START)
    assert isinstance(refused, ErrorMsg) and refused.code == "busy"
    with pytest.raises(RuntimeConflict):
        bench.runtime.set_sim(True)
    assert bench.end().step == "done"
    assert [kind for _, kind in bench.sent].count("park") == 1


def test_a_failed_switch_is_shown_until_the_next_command(bench):
    bench.connect()
    bench.teleop()
    bench.runtime.switch_target("sim", "rest")
    bench.runtime.request_stop("x").result(5)
    assert bench.end().message
    bench.cmd(CommandType.TELEOP_START)
    assert bench.switch is None


def test_the_agent_can_close_during_a_switch(bench):
    bench.connect()
    bench.teleop()
    bench.runtime.switch_target("sim", "rest")
    began = time.monotonic()
    bench.runtime.shutdown()
    assert time.monotonic() - began < 6
    assert not [thread for thread in threading.enumerate() if thread.name == "armlab-switch"]


def test_the_route_answers_at_once_and_needs_control(bench):
    sessions = PanelSessions()
    app = create_app(bench.runtime, sessions=sessions)
    with TestClient(app, base_url=ORIGIN) as client:
        operator, viewer = tab(client, issue(client, sessions)), tab(client)
        with socket_for(client, operator) as ws, socket_for(client, viewer):
            assert client.post("/api/session/take", headers=operator).is_success
            wait_role(ws, True)
            bench.connect(rest=False)

            def post(body, headers=operator):
                return client.post("/api/target", headers=headers, json=body)

            assert post({"to": "sim", "leave": "release"}, viewer).status_code == 403
            for body in ({}, {"to": "moon", "leave": None}, {"to": "sim", "leave": "drop"}):
                assert post(body).status_code == 400
            for raw in (b"", b"{bad json", b"[" * 5_000):
                answer = client.post("/api/target", headers=operator, content=raw)
                assert answer.status_code == 400
            asked = post({"to": "sim", "leave": None})
            assert asked.status_code == 409 and asked.json()["code"] == "needs_choice"
            answer = post({"to": "sim", "leave": "release"})
            assert answer.status_code == 202
            assert answer.json()["switch"] == bench.switch.id
            assert bench.end().step == "done"


@pytest.mark.parametrize("how", ["estop", "stop", "closed tab"])
def test_a_stop_during_the_check_is_not_forgotten(bench, monkeypatch, how):
    """The arm must not start for its rest pose after the Stop."""
    bench.connect()
    bench.teleop()
    bench.sent.clear()
    checking, go_on = threading.Event(), threading.Event()
    refused = []

    def slow():
        checking.set()
        go_on.wait(5)
        return True

    def ask():
        try:
            bench.runtime.switch_target("sim", "rest")
        except RuntimeConflict as exc:
            refused.append(exc)

    monkeypatch.setattr(bench.runtime.jobs, "is_idle", slow)
    asked = threading.Thread(target=ask)
    asked.start()
    assert checking.wait(5)
    began = time.monotonic()
    if how == "closed tab":
        bench.runtime.client_gone()
    else:
        ask_to = {"stop": bench.runtime.request_stop, "estop": bench.runtime.request_estop}[how]
        assert isinstance(ask_to("x").result(5), Ack)
    assert time.monotonic() - began < 1  # it never waits for the check
    go_on.set()
    asked.join(5)
    time.sleep(0.2)
    assert bench.sent == []
    assert bench.runtime.sim is False
    assert [exc.code for exc in refused] == ["busy"]


def _switch_with(bench, monkeypatch, during):
    """Ask for a switch and call ``during`` while it is being checked. Returns the refusals."""
    checking, go_on, refused = threading.Event(), threading.Event(), []

    def slow():
        checking.set()
        go_on.wait(5)
        return True

    def ask():
        try:
            bench.runtime.switch_target("sim", "rest")
        except RuntimeConflict as exc:
            refused.append(exc)

    monkeypatch.setattr(bench.runtime.jobs, "is_idle", slow)
    asked = threading.Thread(target=ask)
    asked.start()
    assert checking.wait(5)
    during()
    go_on.set()
    asked.join(5)
    return refused


def test_a_command_during_the_check_keeps_the_arm(bench, monkeypatch):
    """What was checked is no longer true: a recording that just began must not be ended."""
    bench.connect()
    bench.teleop()
    stopped = []
    stop = bench.runtime.stop_worker_motion
    monkeypatch.setattr(
        bench.runtime, "stop_worker_motion", lambda why: stopped.append(why) or stop(why)
    )
    refused = _switch_with(bench, monkeypatch, lambda: bench.cmd(CommandType.RECORD_START))
    assert [exc.code for exc in refused] == ["busy"]
    assert stopped == [] and bench.runtime.sim is False


def test_a_command_that_still_runs_keeps_the_arm(bench, monkeypatch):
    """Opening a dataset takes a while, and the arm still says TELEOP meanwhile."""
    bench.connect()
    bench.teleop()
    running = concurrent.futures.Future()
    worker = bench.runtime._worker
    with monkeypatch.context() as patch:
        patch.setattr(worker, "submit", lambda cmd: running)
        bench.runtime.submit(Command(type=CommandType.RECORD_START))
    with pytest.raises(RuntimeConflict) as caught:
        bench.runtime.switch_target("sim", "rest")
    assert caught.value.code == "busy"
    running.set_result(None)
    bench.runtime.switch_target("sim", "rest")
    assert bench.end().step == "done"


def test_the_live_view_may_change_during_the_check(bench, monkeypatch):
    bench.connect()
    look = lambda: bench.runtime.submit(  # noqa: E731
        Command(type=CommandType.PREVIEW_SET, args={"mode": "low"})
    ).result(5)
    assert _switch_with(bench, monkeypatch, look) == []
    assert bench.end().step == "done"


def test_a_stop_after_the_change_does_not_say_that_nothing_changed(bench, monkeypatch):
    bench.connect()
    real = AgentRuntime.set_sim

    def then_stop(runtime, sim):
        found = real(runtime, sim)
        runtime.request_stop("x")
        return found

    monkeypatch.setattr(AgentRuntime, "set_sim", then_stop)
    bench.sent.clear()
    bench.runtime.switch_target("sim", "rest")
    found = bench.end()
    assert found.step == "failed"
    assert bench.runtime.sim is True and bench.sent == [(False, "park")]
    assert "not switched" not in found.message
    assert "not connected" in found.message
