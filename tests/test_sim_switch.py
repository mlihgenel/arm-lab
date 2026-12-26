"""Tests for Control's Real arm | Simulation switcher (AgentRuntime.set_sim & POST /api/sim)."""

from __future__ import annotations

import json
import threading

import pytest
from fastapi.testclient import TestClient

from armlab import config, paths
from armlab.agent.__main__ import update_agent_record
from armlab.agent.runtime import AgentRuntime
from armlab.config import SIM_INSTALL, SafetyConfig
from armlab.hw.mock import MockArm
from armlab.hw.sim import SimArm
from armlab.protocol import Ack, Command, CommandType, State
from armlab.setupmode import MockBench
from armlab.web.app import create_app
from armlab.web.sessions import PanelSessions
from tests.test_panel_sessions import ORIGIN, issue, socket_for, tab, wait_role


@pytest.fixture
def env_dirs(tmp_path, monkeypatch):
    for area in ("config", "data", "state"):
        monkeypatch.setenv(f"ARMLAB_{area.upper()}_DIR", str(tmp_path / area))
    monkeypatch.setenv("HF_LEROBOT_CALIBRATION", str(tmp_path / "calib"))
    return tmp_path


def _write_mock_device(name: str = "bench") -> paths.DeviceEntry:
    dev_path = paths.devices_dir() / f"{name}.yaml"
    dev_path.parent.mkdir(parents=True, exist_ok=True)
    dev_path.write_text(
        f"name: {name}\n"
        "robot:\n"
        "  type: mock\n"
        "  id: f1\n"
        "  port: /dev/mock-follower\n"
        "  expected_voltage: [11.5, 13.5]\n"
        "teleop:\n"
        "  type: mock\n"
        "  id: l1\n"
        "  port: /dev/mock-leader\n"
        "  expected_voltage: [4.5, 6.0]\n"
        "cameras:\n  front:\n    type: mock\n    path: mock://0\n",
        encoding="utf-8",
    )
    return paths.resolve_device(str(dev_path))


def _make_runtime(entry: paths.DeviceEntry, *, sim: bool = False) -> AgentRuntime:
    import os

    from armlab.cli.daemon import pid_file

    pf = pid_file()
    pf.parent.mkdir(parents=True, exist_ok=True)
    pf.write_text(
        json.dumps({"pid": os.getpid(), "port": 8765, "stop_token": "tok", "sim": sim}),
        encoding="utf-8",
    )

    def on_change(ent, mode, gen):
        update_agent_record(ent, mode, gen, port=8765, token="tok", sim=runtime.sim)

    runtime = AgentRuntime.running(entry, SafetyConfig(), on_mode_change=on_change, sim=sim)
    on_change(entry, "run", runtime.generation)
    runtime.start()
    return runtime


def test_set_sim_switches_both_ways_updates_agent_record_and_never_connects(env_dirs, monkeypatch):
    entry = _write_mock_device()
    monkeypatch.setattr(config, "sim_available", lambda: True)

    connect_calls: list[str] = []
    monkeypatch.setattr(MockArm, "connect", lambda self: connect_calls.append("mock"))
    monkeypatch.setattr(SimArm, "connect", lambda self: connect_calls.append("sim"))

    runtime = _make_runtime(entry)
    sessions = PanelSessions()
    app = create_app(runtime, sessions=sessions)
    try:
        with TestClient(app, base_url=ORIGIN) as client:
            operator = tab(client, issue(client, sessions))
            viewer = tab(client)
            with socket_for(client, operator) as ws_op, socket_for(client, viewer):
                assert client.post("/api/session/take", headers=operator).is_success
                wait_role(ws_op, True)

                cfg = client.get("/api/config", headers=operator).json()
                assert cfg["sim"] is False
                assert cfg["sim_switch"] is None
                assert cfg["sim_switch_available"] is True

                # Viewer rejected
                assert (
                    client.post("/api/sim", headers=viewer, json={"sim": True}).status_code == 403
                )

                # Non-bool rejected with 400
                assert (
                    client.post("/api/sim", headers=operator, json={"sim": "yes"}).status_code
                    == 400
                )
                assert client.post("/api/sim", headers=operator, json={}).status_code == 400

                # Switch to simulation
                r1 = client.post("/api/sim", headers=operator, json={"sim": True})
                assert r1.status_code == 200 and r1.json()["sim"] is True
                assert runtime.sim is True
                assert runtime.snapshot().state is State.DISCONNECTED
                assert isinstance(runtime._worker.follower, SimArm)
                rec = json.loads((paths.state_dir() / "agent.json").read_text(encoding="utf-8"))
                assert rec["sim"] is True

                # Same mode does NOT stop or rebuild worker
                w_sim = runtime._worker
                r_same = client.post("/api/sim", headers=operator, json={"sim": True})
                assert r_same.status_code == 200 and r_same.json()["sim"] is True
                assert runtime._worker is w_sim

                # Switch back to real arm
                r2 = client.post("/api/sim", headers=operator, json={"sim": False})
                assert r2.status_code == 200 and r2.json()["sim"] is False
                assert runtime.sim is False
                assert runtime.snapshot().state is State.DISCONNECTED
                assert isinstance(runtime._worker.follower, MockArm)
                rec2 = json.loads((paths.state_dir() / "agent.json").read_text(encoding="utf-8"))
                assert rec2["sim"] is False

                assert connect_calls == []
    finally:
        runtime.shutdown()


def test_set_sim_refuses_when_connected_estop_job_missing_mujoco_or_builtin_sim(
    env_dirs, monkeypatch
):
    entry = _write_mock_device()
    monkeypatch.setattr(config, "sim_available", lambda: False)
    runtime = _make_runtime(entry)
    sessions = PanelSessions()
    app = create_app(runtime, sessions=sessions)
    try:
        with TestClient(app, base_url=ORIGIN) as client:
            operator = tab(client, issue(client, sessions))
            with socket_for(client, operator) as ws:
                assert client.post("/api/session/take", headers=operator).is_success
                wait_role(ws, True)

                # Missing mujoco -> 409 with SIM_INSTALL, worker unchanged
                old = runtime._worker
                r_mj = client.post("/api/sim", headers=operator, json={"sim": True})
                assert r_mj.status_code == 409 and SIM_INSTALL in r_mj.json()["error"]
                assert runtime._worker is old

                # Connected / ESTOP refusals
                monkeypatch.setattr(config, "sim_available", lambda: True)
                assert isinstance(runtime.submit(Command(type=CommandType.CONNECT)).result(5), Ack)
                r_conn = client.post("/api/sim", headers=operator, json={"sim": True})
                assert r_conn.status_code == 409
                assert "Disconnect first" in r_conn.json()["error"]
                assert "setup" not in r_conn.json()["error"].lower()
                # cfg.sim_switch only carries persistent reasons, not transient state
                assert client.get("/api/config", headers=operator).json()["sim_switch"] is None

                assert isinstance(runtime.request_estop("e1").result(5), Ack)
                r_estop = client.post("/api/sim", headers=operator, json={"sim": True})
                assert r_estop.status_code == 409
                assert "unlock" in r_estop.json()["error"].lower()
    finally:
        runtime.shutdown()

    # Built-in sim device -> sim_switch_available is False and /api/sim returns 409
    sim_entry = paths.resolve_device("sim")
    rt_sim = _make_runtime(sim_entry, sim=True)
    app_sim = create_app(rt_sim, sessions=None)
    try:
        with TestClient(app_sim, base_url=ORIGIN) as c_sim:
            cfg = c_sim.get("/api/config").json()
            assert cfg["sim_switch_available"] is False
            assert c_sim.post("/api/sim", json={"sim": False}).status_code == 409
            assert c_sim.post("/api/sim", json={"sim": True}).status_code == 409
    finally:
        rt_sim.shutdown()

    # Setup mode -> 409
    rt_setup = AgentRuntime(wizard=MockBench().wizard(persist_mock=True), safety=SafetyConfig())
    app_setup = create_app(rt_setup, sessions=None)
    try:
        with TestClient(app_setup, base_url=ORIGIN) as c_setup:
            assert c_setup.post("/api/sim", json={"sim": True}).status_code == 409
    finally:
        rt_setup.shutdown()


def test_set_sim_recovery_blocked_and_estop_during_transition(env_dirs, monkeypatch):
    entry = _write_mock_device()
    monkeypatch.setattr(config, "sim_available", lambda: True)
    runtime = _make_runtime(entry)
    try:
        # 1. New worker fails to start -> recovers old mode and agent.json
        orig_build = runtime._build_worker
        calls = 0

        def fail_once(ent):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise RuntimeError("boom")
            return orig_build(ent)

        monkeypatch.setattr(runtime, "_build_worker", fail_once)
        with pytest.raises(Exception, match="boom"):
            runtime.set_sim(True)
        assert runtime.sim is False
        rec = json.loads((paths.state_dir() / "agent.json").read_text(encoding="utf-8"))
        assert rec["sim"] is False
        monkeypatch.setattr(runtime, "_build_worker", orig_build)

        # 2. E-STOP during transition -> new worker starts in ESTOP
        entered = threading.Event()
        release = threading.Event()

        def slow_build(ent):
            entered.set()
            release.wait(2.0)
            return orig_build(ent)

        monkeypatch.setattr(runtime, "_build_worker", slow_build)
        err: list[Exception] = []
        t = threading.Thread(target=lambda: runtime.set_sim(True))
        t.start()
        assert entered.wait(2.0)
        assert isinstance(runtime.request_estop("mid-switch").result(5), Ack)
        release.set()
        t.join(3.0)
        assert not err
        assert runtime.sim is True
        assert runtime.snapshot().state is State.ESTOP
        assert isinstance(runtime.submit(Command(type=CommandType.ESTOP_RESET)).result(5), Ack)
        assert runtime.snapshot().state is State.DISCONNECTED

        # 3. Old worker fails to stop -> _blocked, no new worker built
        built_after_block = False

        def fail_if_called(ent):
            nonlocal built_after_block
            built_after_block = True
            return orig_build(ent)

        with monkeypatch.context() as patch:  # the shutdown below really stops the worker
            patch.setattr(runtime, "_stop_worker", lambda w, timeout=None: False)
            patch.setattr(runtime, "_build_worker", fail_if_called)
            with pytest.raises(Exception, match="Hardware release"):
                runtime.set_sim(False)
        assert runtime._blocked is True
        assert not built_after_block
    finally:
        runtime.shutdown()
