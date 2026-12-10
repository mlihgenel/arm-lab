"""USB serial port listing and the serial-number lock (armlab/serialports.py), per OS."""

from __future__ import annotations

import errno
from types import SimpleNamespace

import pytest

from armlab import serialports
from armlab.config import ArmConfig
from armlab.hw.lerobot_backend import LeRobotArm
from armlab.worker import _is_comm_error


def _port(device, serial=None, vid=0x1A86, description="USB Single Serial"):
    return SimpleNamespace(device=device, serial_number=serial, vid=vid, description=description)


@pytest.fixture
def ports(monkeypatch):
    def use(platform, listed, by_id=None):
        monkeypatch.setattr(serialports.sys, "platform", platform)
        monkeypatch.setattr(serialports, "_comports", lambda: listed)
        monkeypatch.setattr(serialports, "_by_id_links", lambda: by_id or {})

    return use


def test_windows_lists_usb_com_ports_only(ports):
    ports("win32", [_port("COM4", "A1"), _port("COM1", vid=None), _port("COM7", "B2")])
    assert [(p.device, p.serial_number) for p in serialports.list_ports()] == [
        ("COM4", "A1"),
        ("COM7", "B2"),
    ]
    assert serialports.find("com4").serial_number == "A1"  # Windows ignores the case
    assert serialports.present("COM7") and not serialports.present("COM9")


def test_macos_uses_tty_names_and_skips_bluetooth(ports):
    ports(
        "darwin",
        [
            _port("/dev/cu.usbmodem58FA1", "58FA1"),
            _port("/dev/cu.Bluetooth-Incoming-Port", vid=None),
        ],
    )
    assert [p.device for p in serialports.list_ports()] == ["/dev/tty.usbmodem58FA1"]
    assert serialports.find("/dev/cu.usbmodem58FA1").serial_number == "58FA1"


def test_linux_prefers_the_by_id_link(ports, monkeypatch):
    link = "/dev/serial/by-id/usb-1a86_USB_Single_Serial_FOLLOWER-if00"
    ports("linux", [_port("/dev/ttyACM0", "0123456789")], {"/dev/ttyACM0": link})
    monkeypatch.setattr(serialports.os.path, "realpath", lambda p: "/dev/ttyACM0")
    assert [p.device for p in serialports.list_ports()] == [link]
    assert serialports.find(link).serial_number == "0123456789"


def test_serial_mismatch_explains_swapped_cables(ports):
    ports("win32", [_port("COM4", "LEADER1"), _port("COM5", "FOLLOW1")])
    assert serialports.serial_mismatch("COM5", "FOLLOW1") is None
    assert serialports.serial_mismatch("COM5", None) is None  # nothing recorded
    assert serialports.serial_mismatch("COM9", "FOLLOW1") is None  # unplugged: reported elsewhere
    assert "swapped" in serialports.serial_mismatch("COM4", "FOLLOW1")


def test_connect_refuses_a_swapped_arm_before_touching_the_bus(ports):
    ports("win32", [_port("COM4", "LEADER1")])
    cfg = ArmConfig(
        type="so101_follower", id="f", port="COM4", expected_voltage=(11, 13.5),
        usb_serial="FOLLOW1",
    )  # fmt: skip
    arm = LeRobotArm("follower", cfg, None)
    arm.dev = SimpleNamespace(bus=None)  # any bus access would fail the test
    with pytest.raises(RuntimeError, match="swapped"):
        arm.connect()


def test_windows_serial_errors_count_as_a_lost_link():
    gone = OSError(errno.EINVAL, "The device does not recognize the command")
    gone.winerror = 22
    assert _is_comm_error(gone)
    assert not _is_comm_error(OSError(errno.ENOSPC, "disk full"))
