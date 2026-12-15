"""Which calibration file belongs to an arm, read from the arm itself.

The calibration a motor uses lives in its own registers (homing offset, position limits): LeRobot
writes them there from the file. So the file that belongs to an arm is the one whose values equal
what the motors hold, which is also what Connect checks (``is_calibrated``). Guessing by name or
date once offered an old ``leader`` file for an arm calibrated as ``my_leader``.

Reading is the same as the start of Connect: the bus is opened and the registers are read. Nothing
is written to a motor, torque is not touched and ``configure()`` is not called; the port is then
closed without talking to the motors. It runs in a child process, so a hung serial port is killed
instead of blocking the setup page.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

FIELDS = ("homing_offset", "range_min", "range_max")  # what LeRobot's is_calibrated compares
FOLDERS = {"follower": ("robots", "so_follower"), "leader": ("teleoperators", "so_leader")}
PROBE_ID = "armlab_calibration_check"  # no such file: LeRobot loads no calibration for it

Calibration = dict[str, dict[str, int]]  # joint -> field -> value


class CalibCheckError(Exception):
    """The arm could not be read. The text is shown to the user."""


def read_in_process(role: str, port: str, usb_serial: str | None) -> Calibration:
    """Open the arm's bus, read its calibration registers, close it. Writes nothing."""
    from armlab import serialports
    from armlab.config import ArmConfig
    from armlab.hw import lerobot_compat
    from armlab.hw.lerobot_backend import LeRobotArm

    if role not in FOLDERS:
        raise CalibCheckError(f"unknown arm {role!r}")
    if mismatch := serialports.serial_mismatch(port, usb_serial):
        raise CalibCheckError(f"{role}: {mismatch}")  # before opening a motor port
    try:
        cfg = ArmConfig(
            type=f"so101_{role}",
            id=PROBE_ID,
            port=port,
            expected_voltage=(0.0, 100.0),  # not used: nothing is checked but the registers
            usb_serial=usb_serial,
        )
    except ValueError as exc:
        raise CalibCheckError(f"{role}: {exc}") from exc
    with tempfile.TemporaryDirectory() as empty:  # LeRobot may create its calibration folder
        arm = LeRobotArm(role, cfg, empty)
        bus = arm.bus
        try:
            bus.connect()
            motors = bus.read_calibration()
        except Exception as exc:
            raise CalibCheckError(
                f"the {role} arm did not answer on {port}: {type(exc).__name__}: {exc}. "
                "Is its power on?"
            ) from exc
        finally:
            lerobot_compat.force_close(bus)  # no motor writes while closing
    return {joint: {f: int(getattr(cal, f)) for f in FIELDS} for joint, cal in motors.items()}


def read(role: str, port: str, usb_serial: str | None, timeout: float) -> Calibration:
    """:func:`read_in_process` in a child process. Raises :class:`CalibCheckError`."""
    request = json.dumps({"role": role, "port": port, "usb_serial": usb_serial})
    try:
        done = subprocess.run(
            [sys.executable, "-m", "armlab.calibcheck", request],
            capture_output=True,
            text=True,
            timeout=timeout,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired:
        raise CalibCheckError(
            f"the {role} arm did not answer in {timeout:.0f} s. Is its power on?"
        ) from None
    last = done.stdout.strip().splitlines()[-1:] or [""]
    try:
        reply = json.loads(last[0])
    except ValueError:
        detail = (done.stderr or done.stdout).strip().splitlines()[-1:] or ["no answer"]
        raise CalibCheckError(f"reading the {role} arm failed: {detail[0][:200]}") from None
    if "error" in reply:
        raise CalibCheckError(str(reply["error"]))
    return reply["motors"]


def load_file(path: Path) -> Calibration:
    """A LeRobot calibration file: ``{joint: {"id", "drive_mode", "homing_offset", ...}}``."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not data:
        raise ValueError("not a calibration file")
    out: Calibration = {}
    for joint, values in data.items():
        if not isinstance(values, dict):
            raise ValueError(f"{joint}: not a calibration entry")
        out[joint] = {}
        for f in FIELDS:
            v = values.get(f)
            if isinstance(v, bool) or not isinstance(v, int):
                raise ValueError(f"{joint}: {f} is missing or not a whole number")
            out[joint][f] = v
    return out


def compare(motors: Calibration, folder: Path, role: str) -> list[dict[str, Any]]:
    """:func:`compare_files` for the files of ``role`` in one calibration root."""
    kind, name = FOLDERS[role]
    return compare_files(motors, [(p, {}) for p in sorted((folder / kind / name).glob("*.json"))])


def compare_files(
    motors: Calibration, files: list[tuple[Path, dict[str, Any]]]
) -> list[dict[str, Any]]:
    """Each calibration file against the motors, matching ones first.

    Each entry: ``id``, ``path``, ``match`` (the motors hold exactly this file's values, as
    Connect requires), ``differs`` (how many joints differ), ``error`` for a file that cannot be
    read, plus the caller's facts about the file (where it was found).
    """
    results = []
    for path, facts in files:
        entry: dict[str, Any] = {
            "id": path.stem,
            "path": str(path),
            "match": False,
            "differs": None,
            "error": None,
            **facts,
        }
        try:
            data = load_file(path)
        except (OSError, UnicodeError, ValueError) as exc:
            entry["error"] = str(exc)
            results.append(entry)
            continue
        if set(data) != set(motors):
            entry["differs"] = len(set(data) ^ set(motors))
            entry["error"] = "the joints differ from this arm's motors"
        else:
            differs = sum(1 for joint in motors if data[joint] != motors[joint])
            entry["differs"] = differs
            entry["match"] = differs == 0
        results.append(entry)
    results.sort(key=lambda e: (not e["match"], e["error"] is not None, e["id"], e["path"]))
    return results


def _main(argv: list[str]) -> int:
    """``python -m armlab.calibcheck '{json}'``: one JSON line, never a traceback."""
    try:
        body = json.loads(argv[0])
        motors = read_in_process(str(body["role"]), str(body["port"]), body.get("usb_serial"))
        out: dict[str, Any] = {"motors": motors}
    except CalibCheckError as exc:
        out = {"error": str(exc)}
    except Exception as exc:
        out = {"error": f"reading the arm failed: {type(exc).__name__}: {exc}"}
    print(json.dumps(out))
    return 0


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv[1:]))
