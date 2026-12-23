"""USB serial ports of the arms on Linux, macOS and Windows (``armlab setup``, doctor, worker).

Listing uses pyserial, which reads the operating system's device list and never opens a port.
Only USB ports are returned: Bluetooth, debug consoles and built-in serial ports have no USB
vendor id. Each port is named the way the device file should store it:

- Linux: the stable ``/dev/serial/by-id/...`` link when udev made one (``/dev/ttyACM0`` can
  change when cables are replugged), else the plain name;
- macOS: ``/dev/tty.usbmodem...`` (pyserial lists the ``/dev/cu.`` twin; LeRobot's docs and
  existing device files use ``tty.``);
- Windows: ``COM4`` and so on.

A USB adapter's serial number (both SO-101 boards have one) identifies the arm wherever it is
plugged in: the device file keeps it as ``usb_serial``, and the arm is refused at connect when
the port now leads to another adapter (the two arms' cables swapped).
"""

from __future__ import annotations

import glob
import os
import sys
from dataclasses import dataclass

BY_ID_DIR = "/dev/serial/by-id"


@dataclass(frozen=True)
class SerialPort:
    device: str  # the name to put in the device file
    serial_number: str | None
    description: str


def _comports() -> list:
    try:
        from serial.tools import list_ports
    except ImportError:  # pyserial is a dependency; this only guards a broken install
        return []
    return list(list_ports.comports())


def _by_id_links() -> dict[str, str]:
    """Linux: real device -> its /dev/serial/by-id link."""
    links: dict[str, str] = {}
    for link in sorted(glob.glob(f"{BY_ID_DIR}/*")):
        links.setdefault(os.path.realpath(link), link)
    return links


def _name(device: str, by_id: dict[str, str]) -> str:
    if sys.platform.startswith("linux"):
        return by_id.get(os.path.realpath(device), device)
    if sys.platform == "darwin" and device.startswith("/dev/cu."):
        return "/dev/tty." + device.removeprefix("/dev/cu.")
    return device


def list_ports() -> list[SerialPort]:
    """USB serial ports, sorted by name."""
    by_id = _by_id_links() if sys.platform.startswith("linux") else {}
    found = [
        SerialPort(_name(p.device, by_id), p.serial_number or None, p.description or "")
        for p in _comports()
        if p.vid is not None
    ]
    return sorted(found, key=lambda p: p.device)


def port_key(device: str) -> str:
    """Canonical name for comparing aliases without opening a serial device."""
    if sys.platform == "win32":
        return device.replace("/", "\\").upper().removeprefix("\\\\.\\")
    if sys.platform == "darwin" and device.startswith("/dev/cu."):
        device = "/dev/tty." + device.removeprefix("/dev/cu.")
    return os.path.realpath(device)


def find(device: str, ports: list[SerialPort] | None = None) -> SerialPort | None:
    """The listed port a device-file name refers to (by-id link, cu./tty. twin, COM case)."""
    expected = port_key(device)
    for p in list_ports() if ports is None else ports:
        if port_key(p.device) == expected:
            return p
    return None


def is_mock(device: str) -> bool:
    return device.startswith(("mock", "sim://"))


def present(device: str, ports: list[SerialPort] | None = None) -> bool:
    """Whether the adapter is plugged in. A ``/dev`` path is checked on the filesystem (cheap);
    other names (Windows COM ports) against the port list."""
    if is_mock(device):
        return True
    if device.startswith("/dev/"):
        return os.path.exists(device)
    return find(device, ports) is not None


def serial_mismatch(
    device: str, expected: str | None, ports: list[SerialPort] | None = None
) -> str | None:
    """Why ``device`` is not the adapter with serial number ``expected``, or None if it is (or
    no serial number was recorded). Used before connecting and by doctor."""
    if not expected or is_mock(device):
        return None
    port = find(device, ports)
    if port is None:
        return None  # not plugged in: reported separately as a missing port
    if port.serial_number != expected:
        actual = port.serial_number or "none"
        return (
            f"{device} is the USB adapter with serial number {actual}, not {expected}: the arms' "
            "USB cables may be swapped. Swap them back, or re-run `armlab setup --force`"
        )
    return None
