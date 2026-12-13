"""Serial-port setup decisions over caller-supplied snapshots.

These functions do not enumerate devices, prompt, or connect. A caller can pass
``serialports.port_key`` to compare operating-system aliases as the same port.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Literal

from armlab.serialports import SerialPort

PortKey = Callable[[str], str]
PortStatus = Literal["match", "moved", "missing", "mismatch", "unverified", "ambiguous"]


def _literal(name: str) -> str:
    return name


@dataclass(frozen=True)
class PortDelta:
    removed: tuple[SerialPort, ...]
    added: tuple[SerialPort, ...]


@dataclass(frozen=True)
class PortMatch:
    status: PortStatus
    port: SerialPort | None = None


def candidate_ports(
    ports: Iterable[SerialPort], *, key: PortKey = _literal
) -> tuple[SerialPort, ...]:
    """List each port once in name order. Discard conflicting serial metadata for aliases."""
    groups: dict[str, list[SerialPort]] = {}
    for port in sorted(ports, key=lambda item: item.device):
        groups.setdefault(key(port.device), []).append(port)

    candidates = []
    for group in groups.values():
        first = group[0]
        serials = {port.serial_number for port in group if port.serial_number}
        serial = next(iter(serials)) if len(serials) == 1 else None
        candidates.append(SerialPort(first.device, serial, first.description))
    return tuple(candidates)


def unplug_delta(
    before: Iterable[SerialPort], after: Iterable[SerialPort], *, key: PortKey = _literal
) -> PortDelta:
    """Compare snapshots. A renamed port is the same adapter only with a unique USB serial."""
    old = {key(p.device): p for p in candidate_ports(before, key=key)}
    new = {key(p.device): p for p in candidate_ports(after, key=key)}
    old_serials = Counter(p.serial_number for p in old.values() if p.serial_number)
    new_serials = Counter(p.serial_number for p in new.values() if p.serial_number)
    unchanged = {
        name
        for name in old.keys() & new.keys()
        if old[name].serial_number == new[name].serial_number
    }
    moved = {serial for serial, count in old_serials.items() if count == new_serials[serial] == 1}
    return PortDelta(
        tuple(
            p for name, p in old.items() if name not in unchanged and p.serial_number not in moved
        ),
        tuple(
            p for name, p in new.items() if name not in unchanged and p.serial_number not in moved
        ),
    )


def compare_identity(
    expected: SerialPort, ports: Iterable[SerialPort], *, key: PortKey = _literal
) -> PortMatch:
    """Compare one known adapter with fresh observations, without changing any role."""
    current = candidate_ports(ports, key=key)
    expected_key = key(expected.device)
    at_path = next((port for port in current if key(port.device) == expected_key), None)
    if not expected.serial_number:
        return PortMatch("unverified", at_path) if at_path else PortMatch("missing")

    matching = [port for port in current if port.serial_number == expected.serial_number]
    if len(matching) > 1:
        # The same path is observable, but a duplicated serial cannot identify a moved port.
        return PortMatch("unverified", at_path) if at_path in matching else PortMatch("ambiguous")
    if matching:
        (port,) = matching
        return PortMatch("match" if key(port.device) == expected_key else "moved", port)
    return PortMatch("mismatch", at_path) if at_path else PortMatch("missing")


def validate_roles(
    follower: str, leader: str, ports: Iterable[SerialPort], *, key: PortKey = _literal
) -> tuple[str | None, str | None]:
    """Reject a shared port and return USB serials safe to save for explicit choices.

    Missing ports can still be entered for offline setup. A serial used by
    multiple observed ports is not sufficient to identify any of those ports.
    """
    f_key, l_key = key(follower), key(leader)
    if f_key == l_key:
        raise ValueError("Follower and leader cannot use the same serial port")

    current = candidate_ports(ports, key=key)
    counts = Counter(p.serial_number for p in current if p.serial_number)
    serials = {key(p.device): p.serial_number for p in current if counts[p.serial_number] == 1}
    return serials.get(f_key), serials.get(l_key)
