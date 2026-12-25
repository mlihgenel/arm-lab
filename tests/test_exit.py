"""Closing the agent with the arm connected: the arm is held first, and stop and E-STOP work until
the hardware is released."""

from __future__ import annotations

import threading
import time

import pytest

from armlab.config import SafetyConfig
from armlab.protocol import Ack, CommandType, State
from tests.test_recording import FAST, Factory, short_episodes, start, wait_phase  # noqa: F401
from tests.test_worker import Rig

C = CommandType
SLOW_PARK = SafetyConfig(approach_speed=200, approach_max_s=0.6, rest_speed=1, rest_max_s=3)


def closing(rig):
    """Close the agent on another thread, as the server does while it still answers."""
    thread = threading.Thread(target=rig.close)
    thread.start()
    return thread


def goals(rig, since):
    return [name for _, name in rig.calls[since:]].count("write_goal")


@pytest.fixture
def parking(tmp_path):
    """An arm away from its rest pose, on its way there because the agent closes."""
    rig = Rig(safety=SLOW_PARK, rest_path=tmp_path / "mock.rest.yaml")
    rig.cmd(C.CONNECT)
    rig.cmd(C.REST_SAVE)
    rig.cmd(C.TELEOP_START)
    assert rig.wait_for(lambda s: s.job.phase == "follow")
    time.sleep(0.3)
    thread = closing(rig)
    assert rig.wait_for(lambda s: s.state is State.PARKING)
    yield rig, thread
    thread.join(10)


def test_the_park_at_exit_is_shown(parking):
    rig, _ = parking
    time.sleep(0.8)  # longer than a silent worker may take
    snap = rig.worker.snapshot()
    assert snap.state is State.PARKING and snap.job.phase == "parking" and not snap.worker_stale


@pytest.mark.parametrize("how", ["request_estop", "request_stop"])
def test_the_park_at_exit_can_be_stopped(parking, how):
    rig, thread = parking
    assert isinstance(getattr(rig.worker, how)("x").result(0.5), Ack)
    mark = len(rig.calls)
    thread.join(2)
    assert not thread.is_alive() and not rig.follower.connected
    assert goals(rig, mark) == 0


@pytest.mark.parametrize("how", ["request_estop", "request_stop"])
@pytest.mark.parametrize("slow", ["save_episode", "close"])
def test_a_stop_is_heard_while_the_recording_closes(tmp_path, short_episodes, how, slow):  # noqa: F811
    """Writing the video can take minutes. The arm is held meanwhile, and after a stop it is not
    moved to its rest pose either."""
    factory = Factory()
    rig = Rig(
        safety=FAST,
        rest_path=tmp_path / "mock.rest.yaml",
        dataset_factory=factory,
        write_root=tmp_path / "datasets",
    )
    release = threading.Event()
    rig.cmd(C.CONNECT)
    rig.cmd(C.REST_SAVE)
    start(rig, episodes=2, episode_s=0.3)
    assert wait_phase(rig, "ready")
    real, inside = getattr(factory.made[0], slow), threading.Event()

    def held_up():
        inside.set()
        release.wait(8)
        real()

    setattr(factory.made[0], slow, held_up)
    if slow == "save_episode":
        rig.cmd(C.RECORD_NEXT)
        assert wait_phase(rig, "saving")
    thread = closing(rig)
    try:
        assert inside.wait(3)
        time.sleep(0.7)
        assert not rig.worker.snapshot().worker_stale
        mark = len(rig.calls)
        time.sleep(0.2)
        assert goals(rig, mark) == 0  # held, it does not follow the leader any more
        assert isinstance(getattr(rig.worker, how)("x").result(0.5), Ack)
    finally:
        release.set()
        thread.join(10)
    assert goals(rig, mark) == 0 and factory.made[0].closed and not rig.follower.connected


def test_a_control_timeout_says_what_happened(caplog):
    rig = Rig(safety=SafetyConfig(worker_tick_timeout_ms=300))
    try:
        rig.cmd(C.CONNECT)
        rig.cmd(C.TELEOP_START)
        real = rig.leader.read_positions

        def held_up():
            rig.leader.read_positions = real
            time.sleep(0.6)
            return real()

        rig.leader.read_positions = held_up
        # While the tick still hangs, the message can be that the worker does not respond.
        assert rig.wait_for(lambda s: s.state is State.ESTOP and "held up for 0." in s.message)
        assert "no tick for" in caplog.text and "processor time" in caplog.text
        rig.cmd(C.ESTOP_RESET)
        assert rig.wait_for(lambda s: s.state is State.IDLE and not s.message)
    finally:
        rig.close()


def test_a_first_camera_that_hangs_does_not_hold_up_disconnect(monkeypatch):
    import armlab.worker as worker_mod

    monkeypatch.setattr(worker_mod, "EXTRA_CLOSE_TIMEOUT_S", 0.3)
    rig, release = Rig(), threading.Event()
    try:
        rig.cmd(C.CONNECT)
        real, opened = rig.camera.disconnect, []
        connect = rig.camera.connect
        rig.camera.disconnect = lambda: (release.wait(8), real())
        rig.camera.connect = lambda: (opened.append(1), connect())
        t = time.monotonic()
        assert isinstance(rig.cmd(C.DISCONNECT), Ack)
        assert time.monotonic() - t < 1.5
        assert rig.state is State.DISCONNECTED and not rig.follower.connected
        assert rig.worker.setup_refusal()  # its release is not confirmed
        rig.cmd(C.CONNECT)  # the arm can be used; nobody opens a camera that is being closed
        assert rig.state is State.IDLE and not opened
        assert "busy" in rig.worker.snapshot().camera.problem
        release.set()
        assert rig.wait_for(lambda s: opened and not s.camera.problem, timeout=6)
    finally:
        release.set()
        rig.close()


def test_ctrl_c_again_stops_the_arm_and_a_third_time_leaves():
    """The server answers until the arm is released, so that its E-STOP works. Only a third Ctrl-C
    does not wait."""
    import signal
    import urllib.request

    import uvicorn

    from armlab.agent.__main__ import _agent_server

    async def app(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"here"})

    calls, release, up = [], threading.Event(), threading.Event()
    config = uvicorn.Config(app, port=0, lifespan="off", log_level="error")
    server = _agent_server(
        config,
        up.set,
        lambda: (calls.append("release"), release.wait(8)),
        lambda: calls.append("stop"),
    )
    thread = threading.Thread(target=server.run)
    thread.start()
    try:
        assert up.wait(5)
        port = server.servers[0].sockets[0].getsockname()[1]

        def answers():
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=2) as got:
                return got.read() == b"here"

        server.handle_exit(signal.SIGINT, None)
        time.sleep(0.4)
        assert calls == ["release"] and answers()
        server.handle_exit(signal.SIGINT, None)
        time.sleep(0.4)
        assert "stop" in calls and answers()  # it may still be writing a recording
        server.handle_exit(signal.SIGINT, None)
        thread.join(3)
        assert not thread.is_alive() and calls.count("release") == 1
    finally:
        release.set()
        thread.join(10)
