"""USB cable pulled while connected (2026-12-09): fail clearly, then reconnect cleanly."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest

from armlab.hw.lerobot_backend import LeRobotArm, LeRobotCamera
from armlab.protocol import Ack, CommandType, FailureHint, State
from tests.test_worker import make

C = CommandType


def test_worker_releases_hardware_when_the_bus_dies_and_can_reconnect():
    r = make()
    try:
        r.cmd(C.CONNECT)
        r.cmd(C.TELEOP_START)
        original = r.leader.read_positions

        def dead():
            raise OSError(5, "Input/output error")

        r.leader.read_positions = dead
        assert r.wait_for(lambda s: s.state == State.ERROR, timeout=2)
        snap = r.worker.snapshot()
        assert snap.failure_hint == FailureHint.LINK_LOST
        assert "Lost communication" in snap.message
        assert not r.follower.connected and not r.leader.connected  # released, no retry storm
        calls_after = len(r.calls)
        time.sleep(0.3)
        assert len(r.calls) == calls_after, "ERROR must not keep polling a dead bus"

        r.leader.read_positions = original  # cable plugged back in
        assert isinstance(r.cmd(C.CONNECT), Ack)
        assert r.worker.snapshot().state == State.IDLE
    finally:
        r.close()


class _FakePort:
    def __init__(self):
        self.is_open = False
        self.is_using = False
        self.ser = None


class _FakeBus:
    """Mimics FeetechMotorsBus/PortHandler behaviour after the USB device disappeared."""

    def __init__(self):
        self.port_handler = _FakePort()
        self.dead = False

    @property
    def is_connected(self):
        return self.port_handler.is_open

    def connect(self):
        if self.port_handler.is_open:
            raise RuntimeError("FeetechMotorsBus is already connected.")
        self.port_handler.is_open = True
        self.port_handler.ser = SimpleNamespace(close=self._close)

    def _close(self):
        if self.dead:
            raise OSError(5, "Input/output error")

    def disconnect(self, disable_torque=True):
        self.port_handler.is_using = True  # stuck mid-transaction
        raise OSError(5, "Input/output error")


def _arm(bus):
    arm = LeRobotArm.__new__(LeRobotArm)  # skip __init__: no LeRobot on CI
    arm.role = "follower"
    arm.dev = SimpleNamespace(bus=bus, calibration={}, configure=lambda: None)
    arm.configured = True
    arm.connect_jump_raw = None
    return arm


def test_backend_disconnect_on_a_dead_port_still_closes_it():
    bus = _FakeBus()
    bus.connect()
    bus.dead = True
    arm = _arm(bus)
    with pytest.raises(OSError):
        arm.disconnect(torque_off=True)
    assert bus.port_handler.is_open is False and bus.port_handler.is_using is False
    assert arm.configured is False


def test_backend_connect_recovers_a_port_left_open():
    bus = _FakeBus()
    bus.connect()  # left open by a failed disconnect
    bus.dead = True
    arm = _arm(bus)
    bus.dead = False  # cable plugged back in
    arm._calibration_matches = lambda: False  # stop after opening the bus
    arm.connect()  # must not raise "already connected"
    assert bus.port_handler.is_open


def test_lerobot_preview_reads_the_capture_pair_under_one_lock():
    frame = object()
    captured_at = time.perf_counter()

    class Camera:
        is_connected = True
        frame_lock = threading.Lock()

        @property
        def latest_frame(self):
            assert self.frame_lock.locked()
            return frame

        @property
        def latest_timestamp(self):
            assert self.frame_lock.locked()
            return captured_at

    adapter = LeRobotCamera(
        SimpleNamespace(dev=SimpleNamespace(cameras={"front": Camera()})), "front"
    )
    pixels, stamp = adapter.read_latest(500)
    assert pixels is frame
    assert stamp == adapter.latest_timestamp()
    captured_at -= 1
    with pytest.raises(TimeoutError):
        adapter.read_latest(200)


def test_lerobot_is_loaded_on_connect_not_at_startup():
    """An idle agent must not import LeRobot/PyTorch (the device may be shared with other work)."""
    import subprocess
    import sys

    code = (
        "import sys; from pathlib import Path; "
        "from armlab.config import load_device; from armlab.hw.factory import "
        "build_backends, build_dataset_factory, backend_versions; "
        "d = load_device(Path('examples/devices/so101.yaml')); "
        "f, l, c = build_backends(d); build_dataset_factory(d, f); backend_versions(d); "
        "l.disconnect(torque_off=True); c.disconnect(); "
        "print('lerobot' in sys.modules, 'torch' in sys.modules)"
    )
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    out = subprocess.run(
        [sys.executable, "-c", code], cwd=root, capture_output=True, text=True, check=True
    )
    assert out.stdout.split() == ["False", "False"], out.stderr
