"""Unit tests for the state tables, config validation and safety thresholds."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from armlab.config import DeviceConfig, SafetyConfig, load_device, load_safety
from armlab.hw.base import Health
from armlab.paths import BUILTIN_DEVICES
from armlab.protocol import CommandType, FailureHint, State
from armlab.safety import evaluate
from armlab.state import (
    ALLOWED,
    ALWAYS_ALLOWED,
    VALID_TRANSITIONS,
    InvalidTransition,
    check_transition,
    is_allowed,
    is_valid_transition,
)

ROOT = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------- state tables


def test_every_state_has_rows():
    assert set(ALLOWED) == set(State)
    assert set(VALID_TRANSITIONS) == set(State)


def test_stop_and_estop_allowed_everywhere():
    for state in State:
        for cmd in ALWAYS_ALLOWED:
            assert is_allowed(state, cmd)


def test_every_command_is_allowed_somewhere():
    allowed_anywhere = set().union(*ALLOWED.values()) | ALWAYS_ALLOWED
    assert allowed_anywhere == set(CommandType) - {CommandType.REPLAY_START}  # reserved


def test_motion_commands_rejected_when_disconnected():
    for cmd in (CommandType.TELEOP_START, CommandType.RECORD_START, CommandType.REPLAY_START):
        assert not is_allowed(State.DISCONNECTED, cmd)


def test_estop_state_only_accepts_reset_and_disconnect():
    assert ALLOWED[State.ESTOP] == {CommandType.ESTOP_RESET, CommandType.DISCONNECT}


def test_estop_reachable_from_every_active_state():
    for src in (State.IDLE, State.TELEOP, State.RECORDING, State.RESETTING, State.SAVING):
        assert is_valid_transition(src, State.ESTOP)


def test_invalid_transition_raises():
    with pytest.raises(InvalidTransition):
        check_transition(State.DISCONNECTED, State.TELEOP)
    with pytest.raises(InvalidTransition):
        check_transition(State.ESTOP, State.TELEOP)  # must go through estop_reset -> IDLE
    check_transition(State.ESTOP, State.IDLE)
    check_transition(State.IDLE, State.IDLE)  # staying put is always fine


def test_error_can_only_reconnect_or_disconnect():
    assert VALID_TRANSITIONS[State.ERROR] == {State.CONNECTING, State.DISCONNECTED}


# ---------------------------------------------------------------- config


def test_shipped_configs_load():
    mock = load_device(BUILTIN_DEVICES / "mock.yaml")
    example = load_device(ROOT / "examples/devices/so101.yaml")
    assert mock.is_mock and not example.is_mock
    assert example.robot.port.startswith("/dev/serial/by-id/")
    assert load_safety(ROOT / "examples/safety.yaml").estop_mode == "hold"


def _mock_dict() -> dict:
    return yaml.safe_load((BUILTIN_DEVICES / "mock.yaml").read_text())


# "::1" too: `armlab stop` reaches the agent at 127.0.0.1, so one on ::1 was killed unparked.
@pytest.mark.parametrize("host", ["0.0.0.0", "192.168.1.5", "::", "::1"])
def test_non_loopback_host_rejected(host):
    d = _mock_dict()
    d["server"]["host"] = host
    with pytest.raises(ValidationError):
        DeviceConfig.model_validate(d)


@pytest.mark.parametrize("port", [0, -1, 65536, 99999])
def test_out_of_range_port_rejected(port):
    d = _mock_dict()
    d["server"]["port"] = port
    with pytest.raises(ValidationError):
        DeviceConfig.model_validate(d)


def test_real_arm_rejects_unstable_linux_port():
    d = yaml.safe_load((ROOT / "examples/devices/so101.yaml").read_text())
    d["robot"]["port"] = "/dev/ttyACM0"
    with pytest.raises(ValidationError, match="by-id"):
        DeviceConfig.model_validate(d)
    for stable in ("/dev/tty.usbmodem58FA1", "COM4", "/dev/serial/by-id/usb-x-if00"):
        d["robot"]["port"] = stable  # macOS and Windows names do not follow plug order
        DeviceConfig.model_validate(d)
    d["robot"].update(port="/dev/ttyACM0", usb_serial="0123456789")
    DeviceConfig.model_validate(d)  # a swap is caught at connect by the serial number


def test_dataset_root_defaults_to_data_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("ARMLAB_DATA_DIR", str(tmp_path))
    assert load_device(BUILTIN_DEVICES / "mock.yaml").datasets.write_root == str(
        tmp_path / "datasets"
    )


def test_teleop_hz_must_cover_record_hz():
    d = _mock_dict()
    d["loop"]["teleop_hz"] = 10
    with pytest.raises(ValidationError):
        DeviceConfig.model_validate(d)


@pytest.mark.parametrize(("teleop", "record", "ok"), [
    (60, 30, True), (60, 20, True), (30, 30, True), (60, 25, False), (60, 29.5, False),
])  # fmt: skip
def test_record_hz_must_divide_teleop_hz(teleop, record, ok):
    d = _mock_dict()
    d["loop"].update(teleop_hz=teleop, record_hz=record)
    if ok:
        assert DeviceConfig.model_validate(d).loop.record_hz == record
    else:
        with pytest.raises(ValidationError, match="divides"):
            DeviceConfig.model_validate(d)


def test_unknown_keys_rejected():
    d = _mock_dict()
    d["robot"]["prot"] = "typo"
    with pytest.raises(ValidationError):
        DeviceConfig.model_validate(d)


def test_expected_voltage_must_be_ordered():
    d = _mock_dict()
    d["robot"]["expected_voltage"] = [13.5, 11.0]
    with pytest.raises(ValidationError):
        DeviceConfig.model_validate(d)


def test_safety_defaults_match_plan():
    s = SafetyConfig()
    assert (s.temperature_c.warn, s.temperature_c.stop) == (65, 70)
    assert s.estop_mode == "hold"


# ---------------------------------------------------------------- safety thresholds

SAFETY = SafetyConfig()


def _health(v: float, temp: float = 27.0) -> Health:
    return Health(voltage_v=v, temperature_c={"shoulder_pan": 25.0, "elbow_flex": temp})


def test_nominal_readings_are_quiet():
    assert evaluate("follower", _health(12.5), SAFETY) == []
    assert evaluate("leader", _health(5.5), SAFETY) == []


@pytest.mark.parametrize(
    ("temp", "level"), [(64.9, None), (65, "warn"), (69.9, "warn"), (70, "stop"), (90, "stop")]
)
def test_temperature_thresholds(temp, level):
    events = evaluate("follower", _health(12.5, temp), SAFETY)
    if level is None:
        assert events == []
    else:
        assert [e.level for e in events] == [level]
        assert events[0].hint == FailureHint.OVERTEMP
        assert "elbow_flex" in events[0].message  # names the hottest joint


@pytest.mark.parametrize(
    ("role", "volts", "level"),
    [
        ("follower", 12.5, None),
        ("follower", 11.0, "warn"),
        ("follower", 10.5, "stop"),
        ("leader", 5.5, None),
        ("leader", 4.6, "warn"),
        ("leader", 4.3, "stop"),
        ("leader", 11.0, None),  # a 12 V reading on the leader is a wiring problem, not undervolt
    ],
)
def test_voltage_thresholds_per_role(role, volts, level):
    events = [e for e in evaluate(role, _health(volts), SAFETY) if e.hint == FailureHint.UNDERVOLT]
    assert [e.level for e in events] == ([level] if level else [])


# ---------------------------------------------------------------- debounce (HealthFilter)

from armlab.safety import HealthFilter  # noqa: E402


def _h(temp: float, v: float = 12.5) -> Health:
    return Health(voltage_v=v, temperature_c={"wrist_flex": temp, "elbow_flex": 31.0})


def test_single_corrupted_temperature_reading_does_not_stop():
    """Replays 2026-12-09: 31 °C, one 83 °C read, back to 31 °C."""
    f = HealthFilter(SAFETY)
    t = 0.0
    for temp in (31, 31, 83, 31, 31):
        events, suspicious = f.update("follower", _h(temp), t)
        assert [e for e in events if e.level == "stop"] == []
        t += 0.5
    assert f.suspicious_total == 2  # the jump up and the jump back are both implausible


def test_persistent_overtemp_stops_after_confirm_readings():
    f = HealthFilter(SAFETY)
    levels = []
    for i in range(4):
        events, _ = f.update("follower", _h(72), i * 0.5)
        levels.append([e.level for e in events])
    assert levels[:2] == [[], []]  # not yet confirmed
    assert "stop" in levels[2] and "stop" in levels[3]


def test_streak_resets_when_the_condition_clears():
    f = HealthFilter(SAFETY)
    for i, temp in enumerate((72, 72, 40, 72, 72)):
        events, _ = f.update("follower", _h(temp), i * 50.0)  # slow, plausible changes
        assert not any(e.level == "stop" for e in events)


def test_undervolt_is_debounced_too():
    f = HealthFilter(SAFETY)
    out = [f.update("follower", _h(31, v=10.0), i * 0.5)[0] for i in range(3)]
    assert out[0] == [] and out[1] == [] and out[2][0].hint == FailureHint.UNDERVOLT


def test_warnings_need_two_readings():
    f = HealthFilter(SAFETY)
    first, _ = f.update("follower", _h(66), 0.0)
    second, _ = f.update("follower", _h(66), 50.0)
    assert first == [] and [e.level for e in second] == ["warn"]
