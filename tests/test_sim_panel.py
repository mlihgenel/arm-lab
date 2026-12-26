"""Simulation preview switching, operator access and recovery without physical hardware."""

from __future__ import annotations

import sys
import time
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from armlab import paths, preview, serialports
from armlab.config import SafetyConfig, load_device
from armlab.hw.mock import MockArm, MockCamera
from armlab.hw.sim import SimArm
from armlab.protocol import Ack, Command, ErrorCode, ErrorMsg, State
from armlab.protocol import CommandType as C
from armlab.web.app import create_app
from armlab.web.sessions import PanelSessions
from armlab.worker import Worker
from tests.test_panel_sessions import ORIGIN, issue, socket_for, tab, wait_role
from tests.test_web_static import _run_panel_script

LEADER_USB = serialports.SerialPort(device="COM2", description="", serial_number="fake-leader")


class MarkedCamera(MockCamera):
    def __init__(self, config, marker):
        super().__init__(config)
        self.marker = marker

    def _synthesise(self, ts):
        return np.full((self.cfg.height, self.cfg.width, 3), self.marker, dtype=np.uint8), ts


def wait_for(predicate, timeout=4.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    pytest.fail("condition did not become true")


def cmd(worker, kind, **args):
    return worker.submit(Command(type=kind, args=args)).result(5)


@pytest.fixture
def sim_worker(monkeypatch):
    device = load_device(paths.BUILTIN_DEVICES / "sim.yaml")
    monkeypatch.setattr(serialports, "list_ports", lambda: [])
    monkeypatch.setattr(preview, "encode_jpeg", lambda frame, **kw: bytes([frame[0, 0, 0]]))
    leader = MockArm("leader", device.teleop)
    follower = MockArm("follower", device.robot, leader=leader)
    recorded = MarkedCamera(device.cameras["front"], 1)
    table = MarkedCamera(device.cameras["front"], 2)
    follower.camera = ("front", recorded)
    follower.overview = table
    worker = Worker(device, SafetyConfig(), follower, leader, recorded)
    worker.start()
    try:
        assert isinstance(cmd(worker, C.CONNECT), Ack)
        assert worker.snapshot().state == State.IDLE
        yield worker, recorded, table
    finally:
        worker.shutdown()


def test_table_default_selected_preview_and_snapshot_do_not_change_observation(sim_worker):
    worker, recorded, table = sim_worker
    assert worker.snapshot().camera.preview_view == "table"
    assert table.connected and recorded.connected
    unsubscribe = worker.preview_subscribe(lambda: None)
    try:
        assert worker.camera_jpeg() == b"\x02"
        wait_for(lambda: (worker.preview_latest() or (0, None))[1] == b"\x02")
        assert set(k for k in worker.follower.observe() if not k.endswith(".pos")) == {"front"}
        assert worker.follower.observe()["front"][0, 0, 0] == 1
        assert isinstance(cmd(worker, C.PREVIEW_SET, view="recorded", fps=12), Ack)
        assert worker.snapshot().camera.preview_view == "recorded"
        assert worker.snapshot().camera.preview_fps == 12
        assert worker.camera_jpeg() == b"\x01"
        wait_for(lambda: (worker.preview_latest() or (0, None))[1] == b"\x01")
        assert isinstance(cmd(worker, C.PREVIEW_SET, view="table"), Ack)
        assert worker.snapshot().camera.preview_fps == 12
        assert worker.camera_jpeg() == b"\x02"
        assert worker.follower.observe()["front"][0, 0, 0] == 1
        assert set(worker.snapshot().cameras) == {"front"}
    finally:
        unsubscribe()


def test_recording_camera_reconnect_keeps_table_attached(sim_worker, monkeypatch):
    worker, recorded, table = sim_worker
    attachments = []
    attach = worker._preview_enc.attach

    def track(camera):
        attachments.append(camera)
        attach(camera)

    monkeypatch.setattr(worker._preview_enc, "attach", track)
    assert isinstance(cmd(worker, C.CAMERA_RECONNECT), Ack)
    wait_for(lambda: worker._camera_job is None and worker.snapshot().camera.problem is None)
    assert worker.snapshot().camera.preview_view == "table"
    assert worker.camera_jpeg() == b"\x02"
    assert worker._preview_enc._camera is table
    assert attachments == []
    assert recorded.connected and table.connected


def test_stale_table_preview_does_not_stop_arm_or_mark_recording_camera(sim_worker, monkeypatch):
    worker, recorded, table = sim_worker
    assert isinstance(cmd(worker, C.TELEOP_START), Ack)
    monkeypatch.setattr(table, "latest_timestamp", lambda: time.perf_counter() - 10)
    wait_for(lambda: worker.snapshot().camera.preview_stale)
    snap = worker.snapshot()
    assert snap.state == State.TELEOP and snap.camera.problem is None
    assert snap.cameras["front"].ready and snap.message is None
    assert worker.camera_jpeg() is None
    assert isinstance(cmd(worker, C.PREVIEW_SET, view="recorded"), Ack)
    wait_for(lambda: not worker.snapshot().camera.preview_stale)
    assert worker.camera_jpeg() == b"\x01"


def test_mock_cannot_change_view_and_invalid_sim_view_is_rejected(sim_worker):
    from tests.test_worker import Rig

    worker, _, _ = sim_worker
    wrong = cmd(worker, C.PREVIEW_SET, view="bogus", fps=12)
    assert isinstance(wrong, ErrorMsg) and wrong.code == ErrorCode.RANGE
    assert worker.snapshot().camera.preview_view == "table"
    rig = Rig()
    try:
        rig.cmd(C.CONNECT)
        refused = rig.cmd(C.PREVIEW_SET, view="table")
        assert isinstance(refused, ErrorMsg) and refused.code == ErrorCode.UNSUPPORTED
    finally:
        rig.close()


def test_viewer_cannot_change_shared_view(sim_worker):
    worker, _, _ = sim_worker
    sessions = PanelSessions()
    with TestClient(create_app(worker, sessions=sessions), base_url=ORIGIN) as client:
        first = tab(client, issue(client, sessions))
        second = tab(client)
        request = {"type": "preview_set", "args": {"view": "recorded"}}
        with socket_for(client, first) as operator, socket_for(client, second) as viewer:
            wait_role(viewer, False)
            assert client.post("/api/session/take", headers=first).is_success
            wait_role(operator, True)
            assert client.post("/api/cmd", headers=second, json=request).status_code == 403
            assert worker.snapshot().camera.preview_view == "table"
            assert client.get("/api/camera/snapshot.jpg", headers=second).content == b"\x02"
            assert client.post("/api/cmd", headers=first, json=request).json()["type"] == "ack"
            assert worker.snapshot().camera.preview_view == "recorded"
            assert client.get("/api/camera/snapshot.jpg", headers=second).content == b"\x01"


@pytest.mark.parametrize("real_leader", [False, True])
def test_sim_process_loss_and_unlock_connect_new_process(monkeypatch, real_leader):
    device = load_device(paths.BUILTIN_DEVICES / "sim.yaml")
    if real_leader:
        device.teleop.type = "so101_leader"
        device.teleop.port = "COM2"
        device.teleop.usb_serial = "fake-leader"
    monkeypatch.setattr(serialports, "list_ports", lambda: [LEADER_USB])
    arm = SimArm(
        device.robot, command=[sys.executable, "-m", "tests.fake_sim"], state_timeout_s=0.5
    )
    leader = MockArm("leader", device.teleop)
    worker = Worker(device, SafetyConfig(), arm, leader)
    worker.start()
    try:
        assert isinstance(cmd(worker, C.CONNECT), Ack)
        wait_for(lambda: worker.snapshot().state == State.IDLE and worker.snapshot().joints)
        assert isinstance(cmd(worker, C.TELEOP_START), Ack)
        proc = arm._proc
        assert proc is not None
        proc.kill()
        wait_for(
            lambda: (
                worker.snapshot().state in (State.ERROR, State.ESTOP)
                and not worker.snapshot().joints
            )
        )
        stopped = worker.snapshot()
        assert stopped.message.startswith(
            "The simulation stopped. Unlock if needed, then press Connect to start a new one. "
            "Details:"
        )
        assert "cable" not in stopped.message.lower()
        if stopped.state == State.ESTOP:
            assert isinstance(cmd(worker, C.ESTOP_RESET), Ack)
            assert worker.snapshot().state == State.DISCONNECTED
        assert isinstance(cmd(worker, C.CONNECT), Ack)
        wait_for(lambda: worker.snapshot().state == State.IDLE and worker.snapshot().joints)
        assert arm._proc is not None and arm._proc is not proc
    finally:
        worker.shutdown()


def test_sim_start_failure_uses_sim_message(monkeypatch):
    device = load_device(paths.BUILTIN_DEVICES / "sim.yaml")
    monkeypatch.setattr(serialports, "list_ports", lambda: [])
    arm = SimArm(
        device.robot, command=[sys.executable, "-m", "tests.fake_sim", "--fault", "exit_on_start"]
    )
    worker = Worker(device, SafetyConfig(), arm, MockArm("leader", device.teleop))
    worker.start()
    try:
        cmd(worker, C.CONNECT)
        snap = worker.snapshot()
        assert snap.state == State.ERROR
        assert (
            snap.message.startswith("The simulation stopped.")
            and "cable" not in snap.message.lower()
        )
    finally:
        worker.shutdown()


def test_sim_with_real_leader_loss_keeps_cable_message(monkeypatch):
    device = load_device(paths.BUILTIN_DEVICES / "sim.yaml")
    device.teleop.type = "so101_leader"
    device.teleop.port = "COM2"
    device.teleop.usb_serial = "fake-leader"
    monkeypatch.setattr(serialports, "list_ports", lambda: [LEADER_USB])
    leader = MockArm("leader", device.teleop)
    follower = MockArm("follower", device.robot, leader=leader)
    worker = Worker(device, SafetyConfig(), follower, leader)
    worker.start()
    try:
        cmd(worker, C.CONNECT)
        assert worker.snapshot().state == State.IDLE

        def unplug():
            raise ConnectionError("leader unplugged")

        monkeypatch.setattr(leader, "read_positions", unplug)
        wait_for(lambda: worker.snapshot().state == State.ERROR and not worker.snapshot().joints)
        assert "cable" in worker.snapshot().message.lower()
        assert "leader unplugged" in worker.snapshot().message
    finally:
        worker.shutdown()


def test_record_unavailable_reason_is_shared_by_config_and_command(sim_worker):
    worker, _, _ = sim_worker  # built without a recorder
    reason = worker.public_config()["recording_unavailable"]
    assert reason
    reply = cmd(worker, C.RECORD_START)
    assert isinstance(reply, ErrorMsg) and reply.message == reason


def test_panel_view_switch_and_unavailable_record():
    _run_panel_script("""
    view.status = {...view.status, state: "IDLE", sim: true, camera: {preview_view: "table"}};
    view.cfg = {sim: true, recording_unavailable: "Recording needs LeRobot."};
    view.operator = true;
    view.connected = true;
    view.allowed = () => true;
    view.formValid = () => true;
    view.preflightReady = () => true;
    assert.equal(view.previewView(), "table");
    const calls = [];
    view.cmd = (type, args) => calls.push([type, args.view]);
    view.setPreviewView("recorded");
    assert.equal(JSON.stringify(calls), JSON.stringify([["preview_set", "recorded"]]));
    assert.equal(view.recordStartEnabled(), false);
    assert.equal(view.recordNote(), view.cfg.recording_unavailable);
    assert(!view.checksHeading().includes("Ready to record"));
    """)


def test_camera_template_has_two_sim_only_views():
    path = Path(__file__).resolve().parents[1] / "armlab/web/templates/parts/camera.html"
    html = path.read_text()
    assert 'x-show="status.sim || cfg?.sim"' in html
    assert "setPreviewView('table')" in html and "setPreviewView('recorded')" in html
    assert 'x-text="T.previewNotRecorded"' in html


def test_panel_virtual_ports_and_simulation_failure_have_no_cable_hint():
    _run_panel_script("""
    view.status = {...view.status, sim: true, state: "ERROR", ports: {follower: true, leader: true},
      failure_hint: "sim_lost",
      message: "The simulation stopped. Unlock if needed, then press Connect to start a new one. " +
        "Details: process ended"};
    view.cfg = {sim: true, robot: {port: "sim://follower"}, teleop: {port: "mock://leader"}};
    assert(view.portRows().every(row => row.text.includes(T.virtualPort)));
    assert(view.diagnosticPort("follower").includes(T.virtualPort));
    assert.equal(view.errorText(), view.status.message);
    view.cfg.teleop.port = "COM2";
    assert(view.portRows().find(row => row.role === "leader").text.includes(T.portPresent));
    assert(view.portRows().find(row => row.role === "follower").text.includes(T.virtualPort));
    """)


def test_the_panel_is_told_why_there_can_be_no_picture(sim_worker, monkeypatch):
    from armlab import worker as module

    worker, _, _ = sim_worker
    assert worker.public_config()["preview_unavailable"] is None
    monkeypatch.setattr(module, "preview_unavailable", lambda: "no OpenCV")
    assert worker.public_config()["preview_unavailable"] == "no OpenCV"
