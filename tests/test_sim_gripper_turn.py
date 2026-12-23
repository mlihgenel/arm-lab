"""The simulated gripper can be turned to match how the leader was calibrated."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from armlab import paths
from armlab.config import SafetyConfig
from armlab.hw.mock import MockArm
from armlab.hw.sim import SimArm
from armlab.protocol import Ack, Command, CommandType, ErrorCode
from armlab.worker import Worker
from tests.test_sim_views import _mock_device, _sim_device
from tests.test_web_look import page
from tests.test_web_static import _run_panel_script


def _sim_worker(path: Path | None) -> Worker:
    device = _sim_device()
    command = [sys.executable, "-m", "tests.fake_sim", "--camera", "front:640x480"]
    follower = SimArm(device.robot, command=command, cameras=device.cameras)
    leader = MockArm("leader", device.teleop)
    return Worker(
        device, SafetyConfig(), follower, leader, follower.camera[1], sim_settings_path=path
    )


def _turn(worker: Worker, turn):
    return worker.submit(Command(type=CommandType.SIM_GRIPPER, args={"turn": turn})).result(5)


def test_the_turn_is_kept_for_the_next_start(tmp_path: Path):
    path = tmp_path / "bench-sim.json"
    worker = _sim_worker(path)
    worker.start()
    try:
        assert _turn(worker, 270).code is ErrorCode.BUSY, "only with a connected arm"
        assert isinstance(worker.submit(Command(type=CommandType.CONNECT)).result(5), Ack)
        for wrong in (45, 360, -90, True, "90", None):
            assert _turn(worker, wrong).code is ErrorCode.RANGE
        assert not path.exists()
        assert isinstance(_turn(worker, 270), Ack)
        assert worker.follower.gripper_turn == 270
        assert worker.snapshot().sim_gripper_turn == 270
    finally:
        worker.shutdown()

    again = _sim_worker(path)
    assert again.follower.gripper_turn == 270
    path.write_text('{"gripper_turn": 45}', encoding="utf-8")
    assert _sim_worker(path).follower.gripper_turn == 0, "a damaged file does not stop the agent"
    path.write_text("[", encoding="utf-8")
    assert _sim_worker(path).follower.gripper_turn == 0


def test_a_turn_that_cannot_be_saved_is_refused(tmp_path: Path):
    blocked = tmp_path / "file"
    blocked.write_text("", encoding="utf-8")
    worker = _sim_worker(blocked / "bench-sim.json")
    worker.start()
    try:
        assert isinstance(worker.submit(Command(type=CommandType.CONNECT)).result(5), Ack)
        assert _turn(worker, 90).code is ErrorCode.INTERNAL
        assert worker.follower.gripper_turn == 0
    finally:
        worker.shutdown()


def test_a_real_arm_refuses_the_turn():
    device = _mock_device()
    worker = Worker(
        device,
        SafetyConfig(),
        MockArm("follower", device.robot),
        MockArm("leader", device.teleop),
    )
    worker.start()
    try:
        assert isinstance(worker.submit(Command(type=CommandType.CONNECT)).result(5), Ack)
        assert _turn(worker, 90).code is ErrorCode.UNSUPPORTED
        assert worker.snapshot().sim_gripper_turn is None
    finally:
        worker.shutdown()


def test_the_setting_is_not_a_device_file(tmp_path: Path):
    entry = paths.DeviceEntry(name="so101", path=tmp_path / "so101.yaml", builtin=False)
    file = paths.sim_settings_file(entry)
    assert file.parent == tmp_path and file.name == "so101-sim.json"


@pytest.mark.parametrize("live", [True, False])
def test_mujoco_turns_the_gripper_and_nothing_else(live: bool):
    pytest.importorskip("mujoco")
    import numpy as np

    from tests.test_sim_server import _sim_arm_with_cameras, _wait_until

    def picture(arm):
        _wait_until(lambda: arm.overview.latest_timestamp() is not None, timeout=5.0)
        return arm.overview.read_latest(500)[0].astype(float)

    arm, _ = _sim_arm_with_cameras()
    if not live:
        arm.set_gripper_turn(270)
    arm.connect()
    try:
        arm.hold()
        before = arm.read_positions()
        if live:
            plain = picture(arm).copy()
            arm.set_gripper_turn(270)
            _wait_until(lambda: np.mean(np.abs(picture(arm) - plain)) > 0.5, timeout=5.0)
        after = arm.read_positions()
        assert all(abs(after[j] - before[j]) < 2.0 for j in before), "same joint values"
    finally:
        arm.disconnect(torque_off=True)


def test_turning_the_body_equals_turning_the_wrist():
    """270 shows for wrist roll 0 what the unturned model shows for -90."""
    mujoco = pytest.importorskip("mujoco")
    import numpy as np

    from armlab.sim import scene

    model = mujoco.MjModel.from_xml_string(scene.build_scene_xml(seed=1000))
    data = mujoco.MjData(model)
    roll = model.joint("wrist_roll").qposadr[0]
    body = model.body("gripper").id
    base = model.body_quat[body].copy()

    def seen(turn: int, degrees: float):
        model.body_quat[body] = scene.turned(base, turn)
        data.qpos[roll] = np.radians(degrees)
        mujoco.mj_forward(model, data)
        return data.xmat[body].copy()

    for turn, degrees in ((0, 0), (90, 90), (180, 180), (270, -90)):
        assert np.allclose(seen(turn, 0), seen(0, degrees), atol=1e-6)


def test_the_button_turns_by_a_quarter_and_only_on_the_simulation_page():
    control = (page.TEMPLATES / "pages/control.html").read_text(encoding="utf-8")
    button = control.split('@click="turnGripper()"')[1].split(">")[0]
    assert ":disabled=\"!allowed('sim_gripper')\"" in button
    row = control.split('@click="turnGripper()"')[0].rsplit("<div", 1)[1]
    assert 'x-show="isSimMode()"' in row
    _run_panel_script(
        """
  const sent = [];
  view.cmd = (type, args) => sent.push([type, args.turn]);
  view.operator = true; view.statusReady = true;
  for (const [state, turn] of [["IDLE", 0], ["TELEOP", 270], ["DISCONNECTED", 0]]) {
    view.status = { ...view.status, state, sim: true, sim_gripper_turn: turn };
    if (view.allowed("sim_gripper")) view.turnGripper();
  }
  assert.deepEqual(sent, [["sim_gripper", 270], ["sim_gripper", 180]]);
"""
    )
