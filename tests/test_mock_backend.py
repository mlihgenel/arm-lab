"""Tests for the mock arm/camera backends (no hardware)."""

from __future__ import annotations

import builtins
import threading
import time

import numpy as np
import pytest

from armlab.config import load_device
from armlab.hw.base import JOINTS
from armlab.hw.mock import FAULTS, MockArm, MockCamera, parse_faults
from armlab.paths import BUILTIN_DEVICES

DEVICE = load_device(BUILTIN_DEVICES / "mock.yaml")


def follower(**kw) -> MockArm:
    return MockArm("follower", DEVICE.robot, **kw)


def leader(**kw) -> MockArm:
    return MockArm("leader", DEVICE.teleop, **kw)


def camera(**kw) -> MockCamera:
    return MockCamera(DEVICE.cameras["front"], **kw)


def test_connect_disconnect_torque() -> None:
    f, ldr = follower(), leader()
    assert not f.connected and not f.torque_on
    f.connect()
    ldr.connect()
    assert f.connected and f.torque_on
    assert ldr.connected and not ldr.torque_on
    f.disconnect(torque_off=False)
    assert not f.connected and f.torque_on
    f.connect()
    f.disconnect(torque_off=True)
    assert not f.connected and not f.torque_on
    f.torque(True)
    assert f.torque_on


def test_leader_in_range_and_time_varying() -> None:
    ldr = leader()
    ldr.connect()
    first = ldr.read_positions()
    time.sleep(0.05)
    second = ldr.read_positions()
    assert first != second
    for pos in (first, second):
        assert set(pos) == set(JOINTS)
        for j, v in pos.items():
            lo = 0.0 if j == "gripper" else -100.0
            assert lo <= v <= 100.0


def test_follower_rest_pose() -> None:
    pos = follower().read_positions()
    assert pos["shoulder_lift"] == pytest.approx(-89.8, abs=0.5)
    assert pos["elbow_flex"] == pytest.approx(89.9, abs=0.5)


def test_follower_tracks_leader() -> None:
    ldr = leader()
    f = follower(leader=ldr)
    f.cfg = f.cfg.model_copy(update={"max_relative_target": None})
    f.connect()
    ldr.connect()
    target = ldr.read_positions()
    f.write_goal(target)
    time.sleep(0.4)
    pos = f.read_positions()
    for j in JOINTS:
        assert pos[j] == pytest.approx(target[j], abs=1.0)


def test_write_goal_clipping_and_unknown_keys() -> None:
    f = follower()
    f.cfg = f.cfg.model_copy(update={"max_relative_target": None})
    sent = f.write_goal({"shoulder_pan": 500, "gripper": -20, "bogus": 1})
    # the mock servos stop at the calibrated range: +-90 deg (half a turn)
    assert sent == {"shoulder_pan": pytest.approx(90.02, abs=0.01), "gripper": 0.0}
    assert f.goal["shoulder_pan"] == sent["shoulder_pan"]


def test_write_goal_max_relative_target() -> None:
    f = follower()  # mock.yaml: max_relative_target = 10
    assert f.cfg.max_relative_target == 10
    cur = f.read_positions()["shoulder_pan"]
    sent = f.write_goal({"shoulder_pan": 90.0})
    assert sent["shoulder_pan"] == pytest.approx(cur + 10, abs=0.5)
    assert f.goal["shoulder_pan"] == sent["shoulder_pan"]


def test_hold() -> None:
    f = follower()
    f.connect()
    f.write_goal({"shoulder_pan": 8.0})
    f.hold()
    assert f.torque_on  # hold does not touch torque ...
    f.torque(False)
    f.hold()
    assert not f.torque_on  # ... and never turns it back on
    assert f.goal["shoulder_pan"] == pytest.approx(f.read_positions()["shoulder_pan"], abs=0.5)


def test_health_defaults_within_expected_voltage() -> None:
    for arm, cfg in ((follower(), DEVICE.robot), (leader(), DEVICE.teleop)):
        h = arm.read_health()
        lo, hi = cfg.expected_voltage
        assert lo <= h.voltage_v <= hi
        assert set(h.temperature_c) == set(JOINTS)
        assert all(20 <= t <= 40 for t in h.temperature_c.values())


def test_health_settable() -> None:
    f = follower()
    f.voltage_v = 9.9
    f.temp_c["elbow_flex"] = 55.0
    h = f.read_health()
    assert h.voltage_v == 9.9 and h.temperature_c["elbow_flex"] == 55.0


def test_fault_overtemp() -> None:
    h = follower(faults={"overtemp"}).read_health()
    assert all(t == 72.0 for t in h.temperature_c.values())


def test_fault_undervolt() -> None:
    assert follower(faults={"undervolt"}).read_health().voltage_v == 10.0
    assert leader(faults={"undervolt"}).read_health().voltage_v == 4.0


def test_fault_port_swap() -> None:
    f_v = follower(faults={"port_swap"}).read_health().voltage_v
    l_v = leader(faults={"port_swap"}).read_health().voltage_v
    assert f_v == pytest.approx(5.5, abs=0.5)
    assert l_v == pytest.approx(12.5, abs=0.5)
    lo, hi = DEVICE.robot.expected_voltage
    assert not lo <= f_v <= hi


def test_calibration_ok_and_mismatch_fix_flow() -> None:
    ok = follower().calibration()
    assert ok.match and ok.calibration_id == "mock_follower"
    assert ok.sha256 == "mock-mock_follower" and ok.diff == {}

    f = follower(faults={"calib_mismatch"})
    bad = f.calibration()
    assert not bad.match
    assert bad.diff["shoulder_pan"]["homing_offset"] == (100, 120)
    assert bad.diff["elbow_flex"]["range_min"] == (900, 950)
    f.write_calibration()
    assert f.calibration().match


def test_camera_frame_shape_dtype_and_motion() -> None:
    cam = camera()
    cam.connect()
    f1, t1 = cam.read_latest(100)
    time.sleep(0.05)
    f2, t2 = cam.read_latest(100)
    assert f1.shape == (480, 640, 3) and f1.dtype == np.uint8
    assert t2 > t1
    assert not np.array_equal(f1, f2)
    cam.disconnect()
    assert not cam.connected


def test_camera_stall_raises_timeout() -> None:
    cam = camera(faults={"camera_stall"})
    cam.connect()
    frame, _ = cam.read_latest(1000)  # first frame is fine
    assert frame.shape == (480, 640, 3)
    time.sleep(0.06)
    with pytest.raises(TimeoutError):
        cam.read_latest(20)


def test_parse_faults() -> None:
    assert parse_faults(None) == frozenset()
    assert parse_faults("") == frozenset()
    assert parse_faults("overtemp, camera_stall") == {"overtemp", "camera_stall"}
    assert parse_faults("slow_save") == {"slow_save"}
    with pytest.raises(ValueError, match="overtemp"):
        parse_faults("nope")
    assert "slow_save" in FAULTS


def test_slow_save_accepted() -> None:
    follower(faults={"slow_save"}).connect()
    camera(faults={"slow_save"}).connect()


def test_call_log_records_thread_name() -> None:
    log: list[tuple[str, str]] = []

    def run() -> None:
        f = follower(call_log=log)
        cam = camera(call_log=log)
        f.connect()
        f.read_positions()
        f.write_goal({"gripper": 10})
        f.read_health()
        f.calibration()
        f.hold()
        f.torque(True)
        f.disconnect(torque_off=True)
        cam.connect()
        cam.read_latest(100)
        cam.disconnect()

    t = threading.Thread(target=run, name="hw-worker")
    t.start()
    t.join()
    assert len(log) == 11
    assert {name for name, _ in log} == {"hw-worker"}
    assert ("hw-worker", "write_goal") in log


def test_no_input_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_a, **_k):
        raise AssertionError("input() called")

    monkeypatch.setattr(builtins, "input", boom)
    f = follower(faults={"calib_mismatch"})
    ldr = leader(leader=None)
    cam = camera()
    for arm in (f, ldr):
        arm.connect()
        arm.calibration()
        arm.write_calibration()
        arm.read_positions()
        arm.write_goal({"gripper": 1})
        arm.read_health()
        arm.hold()
        arm.torque(False)
        arm.disconnect(torque_off=True)
    cam.connect()
    cam.read_latest(100)
    cam.disconnect()
