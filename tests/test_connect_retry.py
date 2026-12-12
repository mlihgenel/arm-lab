"""Exercise the real arm's connect sequence with an acknowledged, fault-injected bus."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from armlab.hw.lerobot_backend import LeRobotArm
from armlab.protocol import CommandType, State
from tests.test_worker import make


class Bus:
    motors = ("shoulder_pan", "shoulder_lift", "elbow_flex")
    is_calibrated = True

    def __init__(self, failures):
        self.failures = failures
        self.attempts = 0
        self._bus = None
        self.positions = dict.fromkeys(self.motors, 100)
        self.torque = dict.fromkeys(self.motors, True)
        self.recovered = []
        self.unreachable = None

    def connect(self):
        assert self._bus is None
        self._bus = SimpleNamespace(close=lambda: None)
        self.attempts += 1

    def sync_read(self, name, *, normalize):
        assert name == "Present_Position" and not normalize
        return self.positions.copy()

    def sync_write(self, name, values, *, normalize):
        assert name == "Goal_Position" and not normalize
        self.goals = values.copy()

    def configure(self):
        assert all(self.torque.values())
        if self.attempts <= self.failures:
            self.torque["shoulder_pan"] = False
            self.positions["shoulder_pan"] += 5
            raise ConnectionError("[TxRxResult] There is no status packet!")

    def read(self, name, motor, *, normalize, num_retry):
        assert name == "Present_Position" and not normalize and num_retry > 0
        if motor == self.unreachable:
            raise ConnectionError("no status packet")
        return self.positions[motor]

    def write(self, name, motor, value, *, normalize, num_retry):
        assert name == "Goal_Position" and not normalize and num_retry > 0
        self.goals[motor] = value

    def enable_torque(self, motor, *, num_retry):
        assert self.goals[motor] == self.positions[motor] and num_retry > 0
        self.torque[motor] = True
        self.recovered.append((self.attempts, motor))


def follower(bus):
    arm = LeRobotArm("follower", SimpleNamespace(port="/unused", usb_serial=None), None)
    arm.dev = SimpleNamespace(bus=bus, configure=bus.configure, calibration={"present": True})
    return arm


def test_dropped_packet_recovers_before_reopening(caplog):
    bus = Bus(1)
    arm = follower(bus)
    arm.connect()
    assert arm.configured and bus.attempts == 2
    assert bus.recovered == [(1, motor) for motor in bus.motors]
    assert "1/3" in caplog.text


def test_persistent_packet_loss_reaches_worker_error(caplog):
    bus = Bus(3)
    rig = make()
    try:
        rig.follower.connect = follower(bus).connect
        rig.cmd(CommandType.CONNECT)
        assert rig.wait_for(lambda s: s.state == State.ERROR)
        assert "3 attempts" in rig.worker.snapshot().message
        assert "no status packet" in rig.worker.snapshot().message
        assert bus.attempts == 3 and bus._bus is None
        assert bus.recovered == [(i, m) for i in (1, 2, 3) for m in bus.motors]
        assert all(f"{i}/3" in caplog.text for i in (1, 2, 3))
    finally:
        rig.close()


def test_unconfirmed_hold_stops_retries_but_attempts_remaining_joints():
    bus = Bus(1)
    bus.unreachable = "shoulder_lift"
    with pytest.raises(RuntimeError, match="shoulder_lift") as error:
        follower(bus).connect()
    assert "no status packet" in str(error.value)
    assert bus.attempts == 1 and bus._bus is None
    assert bus.recovered == [(1, "shoulder_pan"), (1, "elbow_flex")]


def test_wrong_port_is_not_retried():
    bus = Bus(0)
    bus.connect = Mock(side_effect=ConnectionError("Could not connect on port '/unused'."))
    with pytest.raises(ConnectionError, match="port"):
        follower(bus).connect()
    bus.connect.assert_called_once()


def test_calibration_mismatch_does_not_configure_or_retry():
    bus = Bus(0)
    bus.is_calibrated = False
    arm = follower(bus)
    arm.dev.configure = Mock()
    arm.connect()
    assert bus.attempts == 1 and not arm.configured
    arm.dev.configure.assert_not_called()


@pytest.mark.parametrize("error", [RuntimeError("no status packet"), RuntimeError("[TxRxResult]")])
def test_packet_loss_before_configure_reopens_without_enabling_torque(error):
    bus = Bus(0)
    original = bus.connect

    def connect():
        original()
        if bus.attempts == 1:
            raise error

    bus.connect = connect
    arm = follower(bus)
    arm.connect()
    assert arm.configured and bus.attempts == 2 and not bus.recovered


def test_installed_follower_configure_loses_packet_before_yield():
    pytest.importorskip("lerobot")
    from lerobot.motors.motors_bus import SerialMotorsBus
    from lerobot.robots.so_follower import SO101Follower

    bus = Bus(3)
    bus.torque_disabled = SerialMotorsBus.torque_disabled.__get__(bus)
    bus.disable_torque = lambda motors: bus.configure()  # lose the second motor's reply
    arm = follower(bus)
    arm.dev.configure = SO101Follower.configure.__get__(arm.dev)
    with pytest.raises(ConnectionError, match="3 attempts"):
        arm.connect()
    assert bus.recovered == [(i, m) for i in (1, 2, 3) for m in bus.motors]
