"""A computer without a device: the panel opens on a simulated arm, and the setup is a choice."""

from __future__ import annotations

import json
import shutil

import pytest

from armlab import config, paths
from armlab.agent.runtime import AgentRuntime, RuntimeConflict
from armlab.calibfiles import current_path
from armlab.config import SafetyConfig, selected_device
from armlab.protocol import Command, CommandType, State
from armlab.setupmode import WizardError
from tests.test_agent_runtime import SAVE

pytestmark = pytest.mark.skipif(not config.sim_available(), reason="the simulated arm needs MuJoCo")


@pytest.fixture
def empty(tmp_path, monkeypatch):
    for area in ("config", "data", "state"):
        monkeypatch.setenv(f"ARMLAB_{area.upper()}_DIR", str(tmp_path / area))
    monkeypatch.setenv("HF_LEROBOT_CALIBRATION", str(tmp_path / "calib"))
    return tmp_path


@pytest.fixture
def first(empty):
    changes = []
    runtime = AgentRuntime.running(
        paths.resolve_start_device(None),
        SafetyConfig(),
        on_mode_change=lambda entry, mode, gen: changes.append((entry.name, mode, runtime.sim)),
        sim=True,
        mock_bench=True,
    )
    runtime.changes = changes
    runtime.start()
    try:
        yield runtime
    finally:
        runtime.shutdown()


def ports(runtime):
    runtime._wizard.choose("/dev/mock-follower", "/dev/mock-leader")


def test_without_a_device_the_simulated_arm_is_started(empty):
    entry = paths.resolve_start_device(None)
    assert entry.path == paths.BUILTIN_DEVICES / "sim.yaml"
    assert selected_device(entry.path, sim=False).is_sim
    assert paths.needs_setup()


def test_without_the_simulator_the_pretend_arms_are_started(empty, monkeypatch):
    monkeypatch.setattr(config, "sim_available", lambda: False)
    assert paths.resolve_start_device(None).path == paths.BUILTIN_DEVICES / "mock.yaml"


def test_a_device_of_the_person_always_comes_first(empty):
    paths.devices_dir().mkdir(parents=True)
    shutil.copy(paths.BUILTIN_DEVICES / "mock.yaml", paths.devices_dir() / "bench.yaml")
    assert paths.resolve_start_device(None).name == "bench"
    assert not paths.needs_setup()
    # Two devices and no default: which one is meant is not guessed, and no other arm is shown.
    shutil.copy(paths.BUILTIN_DEVICES / "mock.yaml", paths.devices_dir() / "other.yaml")
    with pytest.raises(paths.DeviceNotFound):
        paths.resolve_start_device(None)
    with pytest.raises(paths.DeviceNotFound):
        paths.resolve_start_device("missing")


def test_the_first_setup_can_be_left_and_the_simulated_arm_is_there_again(first):
    assert first.public_config()["needs_setup"] and first.snapshot().mode == "run"
    assert first.begin_setup() == {"mode": "setup"}
    found = first.public_config()
    assert found["setup_cancel"] and found["setup_profile"] is None
    assert first.cancel_setup() == {"mode": "run"}
    assert first.sim and first.snapshot().state is State.DISCONNECTED
    assert first.public_config()["needs_setup"]
    assert not paths.devices_dir().exists() or not list(paths.devices_dir().glob("*.yaml"))


def test_saving_the_first_setup_goes_to_the_real_arms_without_connecting(first):
    first.begin_setup()
    ports(first)
    assert first.save(SAVE)["mode"] == "run"
    snap, found = first.snapshot(), first.public_config()
    assert (first.entry.name, first.sim, snap.sim) == ("bench", False, False)
    assert snap.state is State.DISCONNECTED and not first._worker.follower.connected
    assert not found["needs_setup"] and found["sim_switch_available"]
    # `armlab open` compares the record with what runs.
    assert first.changes == [("sim", "setup", True), ("bench", "run", False)]


def test_a_device_that_does_not_start_leaves_the_setup_open(first, monkeypatch):
    first.begin_setup()
    ports(first)
    build = first._build_worker

    def fail(entry):
        raise OSError("backend unavailable")

    monkeypatch.setattr(first, "_build_worker", fail)
    with pytest.raises(WizardError, match="Device saved"):
        first.save(SAVE)
    assert first.sim and first.snapshot().mode == "setup"
    monkeypatch.setattr(first, "_build_worker", build)
    assert first.save(SAVE)["mode"] == "run" and not first.sim


def test_a_failed_start_puts_the_record_back(first, monkeypatch):
    first.begin_setup()
    ports(first)

    def fail(*_args):
        raise RuntimeError("not published")

    monkeypatch.setattr(first, "_publish_run", fail)
    with pytest.raises(WizardError):
        first.save(SAVE)
    assert first.changes[-1] == ("sim", "setup", True)


def test_the_simulated_arm_must_be_let_go_first(first):
    first.submit(Command(type=CommandType.CONNECT)).result(60)
    with pytest.raises(RuntimeConflict):
        first.begin_setup()
    first.submit(Command(type=CommandType.DISCONNECT)).result(20)
    assert first.begin_setup()["mode"] == "setup"


def test_the_simulation_of_a_real_device_still_refuses_the_setup(empty):
    paths.devices_dir().mkdir(parents=True)
    shutil.copy(paths.BUILTIN_DEVICES / "mock.yaml", paths.devices_dir() / "bench.yaml")
    runtime = AgentRuntime.running(paths.resolve_device(None), SafetyConfig(), sim=True)
    runtime.start()
    try:
        assert not runtime.public_config()["needs_setup"]
        with pytest.raises(RuntimeConflict, match="Simulation"):
            runtime.begin_setup()
    finally:
        runtime.shutdown()


def test_real_arms_are_looked_for_unless_the_bench_was_asked_for(empty):
    runtime = AgentRuntime.running(paths.resolve_start_device(None), SafetyConfig(), sim=True)
    runtime.start()
    try:
        runtime.begin_setup()
        assert not runtime._wizard.mock
    finally:
        runtime.shutdown()


REAL = """
name: so101
robot: {type: so101_follower, id: f, port: /dev/tty.x1, usb_serial: A, expected_voltage: [11, 13]}
teleop: {type: so101_leader, id: l, port: /dev/tty.x2, usb_serial: B, expected_voltage: [4, 6]}
"""


def test_an_arm_without_its_calibration_file_is_named_before_connect(empty):
    """Connect would open the arm only to refuse it. Nothing here opens a port."""
    paths.devices_dir().mkdir(parents=True)
    (paths.devices_dir() / "so101.yaml").write_text(REAL)
    runtime = AgentRuntime.running(paths.resolve_device(None), SafetyConfig())
    try:
        assert runtime.public_config()["uncalibrated"] == ["follower", "leader"]
        file = current_path(empty / "calib", "leader", "l")
        file.parent.mkdir(parents=True)
        file.write_text(json.dumps({}))
        assert runtime.public_config()["uncalibrated"] == ["follower"]
    finally:
        runtime.shutdown()


def test_simulated_and_pretend_arms_need_no_file(first):
    assert first.public_config()["uncalibrated"] == []
    first.begin_setup()
    assert first.public_config()["uncalibrated"] == []
    ports(first)
    first.save(SAVE)
    assert first.public_config()["uncalibrated"] == []
