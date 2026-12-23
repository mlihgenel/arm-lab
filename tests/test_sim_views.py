"""Tests for sim-views worker commands, default 640px width, and panel angle buttons."""

from __future__ import annotations

from pathlib import Path

from armlab.config import ArmConfig, CameraConfig, DeviceConfig, SafetyConfig
from armlab.hw.mock import MockArm, MockCamera
from armlab.hw.sim import SimArm
from armlab.protocol import Ack, Command, CommandType, ErrorCode
from armlab.worker import Worker
from tests import panel_page
from tests.test_web_static import _run_panel_script


def _sim_device() -> DeviceConfig:
    return DeviceConfig(
        name="bench-sim",
        robot=ArmConfig(
            type="sim", id="sim_follower", port="sim://follower", expected_voltage=(11.5, 13.5)
        ),
        teleop=ArmConfig(
            type="mock", id="l1", port="/dev/mock-leader", expected_voltage=(4.5, 6.0)
        ),
        cameras={"front": CameraConfig(type="sim", path="sim://gripper", width=640, height=480)},
    )


def _mock_device() -> DeviceConfig:
    return DeviceConfig(
        name="bench",
        robot=ArmConfig(
            type="mock", id="f1", port="/dev/mock-follower", expected_voltage=(11.5, 13.5)
        ),
        teleop=ArmConfig(
            type="mock", id="l1", port="/dev/mock-leader", expected_voltage=(4.5, 6.0)
        ),
        cameras={"front": CameraConfig(type="mock", path="mock://0")},
    )


def test_worker_preview_angle_and_sim_default_640px(tmp_path: Path):
    import sys
    import time

    dev_sim = _sim_device()
    follower = SimArm(
        dev_sim.robot,
        command=[sys.executable, "-m", "tests.fake_sim", "--camera", "front:640x480"],
        cameras=dev_sim.cameras,
    )
    leader = MockArm("leader", dev_sim.teleop)
    w_sim = Worker(dev_sim, SafetyConfig(), follower, leader, follower.camera[1])
    w_sim.start()
    try:
        deadline = time.monotonic() + 2.0
        while w_sim.snapshot().camera.preview_width is None and time.monotonic() < deadline:
            time.sleep(0.01)
        snap = w_sim.snapshot()
        assert snap.camera.preview_width == 640
        assert snap.camera.preview_angle == "behind"

        assert isinstance(w_sim.submit(Command(type=CommandType.CONNECT)).result(5), Ack)

        r_ok = w_sim.submit(Command(type=CommandType.PREVIEW_SET, args={"angle": "side"})).result(5)
        assert isinstance(r_ok, Ack)
        assert w_sim.snapshot().camera.preview_angle == "side"
        assert follower._overview_angle == "side"

        r_bad = w_sim.submit(
            Command(type=CommandType.PREVIEW_SET, args={"angle": "diagonal"})
        ).result(5)
        assert r_bad.code is ErrorCode.RANGE
    finally:
        w_sim.shutdown()

    dev_mock = _mock_device()
    f_mock = MockArm("follower", dev_mock.robot)
    l_mock = MockArm("leader", dev_mock.teleop)
    c_mock = MockCamera(dev_mock.cameras["front"])
    w_mock = Worker(dev_mock, SafetyConfig(), f_mock, l_mock, c_mock)
    w_mock.start()
    try:
        assert isinstance(w_mock.submit(Command(type=CommandType.CONNECT)).result(5), Ack)
        assert w_mock.snapshot().camera.preview_width == 320
        r_unsup = w_mock.submit(
            Command(type=CommandType.PREVIEW_SET, args={"angle": "side"})
        ).result(5)
        assert r_unsup.code is ErrorCode.UNSUPPORTED
    finally:
        w_mock.shutdown()


def test_panel_angle_buttons_when_sim_and_table_view():
    html = panel_page.html()
    cam = html[html.index('class="panel camera"') :]
    assert "setPreviewAngle('behind')" in cam
    assert "setPreviewAngle('side')" in cam
    assert "setPreviewAngle('top')" in cam

    _run_panel_script(
        """
      view.connected = view.statusReady = view.operator = true;
      view.status = {
        mode: "run", generation: 1, state: "IDLE", sim: true,
        camera: { preview: "normal", preview_view: "table", preview_angle: "behind" },
      };
      assert.equal(view.previewAngle(), "behind");
      const sent = [];
      view.cmd = (type, args) => sent.push([type, args]);
      view.setPreviewAngle("side");
      assert.deepEqual(sent, [["preview_set", { angle: "side" }]]);
    """
    )
