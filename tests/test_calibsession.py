"""Calibrating an arm from the setup page, on pretend motors (no hardware)."""

from __future__ import annotations

import json
import time

import pytest

from armlab import calibcheck, calibfiles
from armlab.calibsession import (
    FULL_TURN,
    HALF_TURN,
    CalibrationError,
    MockCalibBus,
    Session,
    degrees,
)


def recorded(role="leader", bus=None, wait=0.3):
    bus = bus or MockCalibBus(role)
    s = Session(role, bus, poll_s=0.005)
    s.start()
    s.home()
    time.sleep(wait)
    s.finish()
    return s, bus


def test_lerobots_steps_in_order_and_a_file_in_lerobots_format(tmp_path):
    s, bus = recorded()
    assert bus.calls[:3] == ["open", "prepare", "home"]
    out = s.save(tmp_path, "my_leader")
    path = calibfiles.current_path(tmp_path, "leader", "my_leader")
    data = json.loads(path.read_text())
    assert list(data["gripper"]) == ["id", "drive_mode", "homing_offset", "range_min", "range_max"]
    assert path.read_text().startswith('{\n    "shoulder_pan": {\n        "id": 1,')
    assert data["wrist_roll"]["range_min"] == 0 and data["wrist_roll"]["range_max"] == 4095
    assert data["elbow_flex"]["homing_offset"] == bus.offsets["elbow_flex"]
    assert data["elbow_flex"]["range_min"] < HALF_TURN < data["elbow_flex"]["range_max"]
    # written to the motors and read back before the file, then the port closed
    assert bus.calls[-4:] == ["prepare", "write", "read_back", "close"]
    assert out["state"] == "saved" and out["result"]["path"] == str(path)
    assert calibcheck.load_file(path) == {
        j: {f: v[f] for f in calibcheck.FIELDS} for j, v in bus.written.items()
    }


def test_an_existing_file_is_replaced_only_when_confirmed_and_backed_up(tmp_path):
    path = calibfiles.current_path(tmp_path, "leader", "my_leader")
    path.parent.mkdir(parents=True)
    path.write_text('{"old": 1}')
    s, _ = recorded()
    with pytest.raises(CalibrationError, match="already exists"):
        s.save(tmp_path, "my_leader")
    assert path.read_text() == '{"old": 1}' and s.state == "recorded"
    out = s.save(tmp_path, "my_leader", overwrite=True)
    backup = tmp_path / out["result"]["backup"]
    assert backup.read_text() == '{"old": 1}' and path.read_text() != '{"old": 1}'


def test_motors_that_do_not_keep_the_values_leave_the_file_alone(tmp_path):
    bus = MockCalibBus("follower")
    bus.keep_writes = False
    s, _ = recorded("follower", bus)
    with pytest.raises(CalibrationError, match="did not keep"):
        s.save(tmp_path, "f")
    assert not calibfiles.current_path(tmp_path, "follower", "f").exists()
    assert s.state == "error" and bus.calls[-1] == "close"


def test_a_joint_that_never_moved_keeps_recording(tmp_path):
    class Still(MockCalibBus):
        def positions(self):
            return {j: HALF_TURN for j in self.motor_ids()}

    s = Session("leader", Still("leader"), poll_s=0.005)
    s.start()
    s.home()
    time.sleep(0.05)
    with pytest.raises(CalibrationError, match="have not moved"):
        s.finish()
    assert s.state == "recording"
    s.cancel()
    assert s.state == "cancelled"


def test_an_encoder_wrap_stops_the_calibration_and_closes_the_port():
    bus = MockCalibBus("leader")
    bus.jump_at = 0.05
    s = Session("leader", bus, poll_s=0.005)
    s.start()
    s.home()
    time.sleep(0.3)
    assert s.state == "error" and "wrapped" in s.error
    assert bus.calls[-1] == "close"
    with pytest.raises(CalibrationError):
        s.finish()


def test_cancel_after_homing_says_the_motors_changed(tmp_path):
    s = Session("follower", MockCalibBus("follower"), poll_s=0.005)
    s.start()
    s.home()
    s.cancel("Emergency stop")
    assert s.state == "cancelled" and "keep the new middle pose" in s.message
    assert not any(tmp_path.rglob("*.json"))


def test_steps_out_of_order_and_bad_names_are_refused(tmp_path):
    s = Session("leader", MockCalibBus("leader"), poll_s=0.005)
    s.start()
    for call in (s.finish, lambda: s.save(tmp_path, "x")):
        with pytest.raises(CalibrationError):
            call()
    s, _ = recorded()
    for bad in ("", "../x", "a/b", ".hidden"):
        with pytest.raises(CalibrationError, match="not a calibration name"):
            s.save(tmp_path, bad)


def test_status_shows_degrees_from_the_middle_pose():
    assert degrees(HALF_TURN) == 0.0 and degrees(HALF_TURN + 1024) == 90.0
    s, _ = recorded()
    status = s.status()
    assert set(status["joints"]) >= {"elbow_flex", "wrist_roll"}
    assert "min" not in status["joints"]["wrist_roll"]  # full turn: not recorded
    assert status["full_turn"] == list(FULL_TURN)


def test_lerobot_bus_prepare_works_on_both_lerobot_lines(monkeypatch):
    import sys
    from types import ModuleType, SimpleNamespace

    from armlab.calibsession import LeRobotCalibBus

    calls = []

    class New:  # LeRobot 0.7
        def disable_torque(self):
            calls.append("torque off")

        def set_operating_mode(self, mode):
            calls.append(("mode", mode))

    class Old:  # LeRobot 0.4.4
        motors = {"a": 1, "b": 2}

        def disable_torque(self):
            calls.append("torque off")

        def write(self, reg, motor, value):
            calls.append((reg, motor, value))

    feetech = ModuleType("lerobot.motors.feetech")
    feetech.OperatingMode = SimpleNamespace(POSITION=SimpleNamespace(value=0))
    for name in ("lerobot", "lerobot.motors"):
        monkeypatch.setitem(sys.modules, name, ModuleType(name))
    monkeypatch.setitem(sys.modules, "lerobot.motors.feetech", feetech)
    for bus in (New(), Old()):
        b = LeRobotCalibBus("leader", "p", None)
        b._bus = bus
        b.prepare()
    assert calls == [
        "torque off",
        ("mode", "position"),
        "torque off",
        ("Operating_Mode", "a", 0),
        ("Operating_Mode", "b", 0),
    ]
