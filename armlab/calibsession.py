"""Calibrate one SO-101 arm from the setup page: LeRobot's own steps, without its terminal prompts.

LeRobot calibrates an arm in ``calibrate()`` (0.4.4) or ``record_calibration()`` (0.7.1): torque
off, position mode, the arm put in the middle pose, ``set_half_turn_homings()``, then every joint
moved through its range while the minimum and maximum are recorded; ``wrist_roll`` is a full-turn
joint and gets 0..4095 without recording. Those functions wait for ``input()``, so a web page cannot
call them; :class:`Session` runs the same bus steps one at a time instead (as LeLab does), with
LeLab's guards against bad readings and the checks LeLab lacks:

- the old file is copied to ``<id>.json.bak-<time>`` before anything is replaced;
- the values written to the motors are read back and compared before the file is written;
- the file is written atomically and in LeRobot's own format;
- cancel, an emergency stop, a closed tab or a dropped tunnel close the port and change no file.

Homing writes the motors' homing offsets. From then on the old file no longer matches the motors
until the new calibration is saved (or a file is written back to them): Connect refuses the arm
in between, it never moves on a wrong calibration.

The setup server owns the arm while a session runs: no agent, no worker, one session at a time.
"""

from __future__ import annotations

import datetime
import json
import logging
import os
import shutil
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

from armlab import calibcheck, calibfiles
from armlab.hw.base import JOINTS

log = logging.getLogger("armlab.calibration")

FULL_TURN = ("wrist_roll",)  # LeRobot: range 0..resolution-1, not recorded
RESOLUTION = 4096  # STS3215, 12 bit
HALF_TURN = (RESOLUTION - 1) // 2  # 2047: where homing puts the middle pose
MIN_VALID, MAX_VALID = 0, 5000  # LeLab: 0 or below and 5000 or above are bad frames
MAX_JUMP = 2000  # a larger step in one frame is the encoder wrapping (LeLab)
MIN_RANGE = 100  # a smaller sweep is suspicious (LeLab warns)
POLL_S = 0.05  # 20 Hz, as LeLab


class CalibrationError(Exception):
    """A step was refused or failed. The text is shown to the user."""


class CalibBus(Protocol):
    """What a calibration needs from one arm's motor bus."""

    def open(self) -> None: ...
    def prepare(self) -> None: ...  # torque off, position mode
    def home(self) -> dict[str, int]: ...  # set_half_turn_homings: the offsets written
    def positions(self) -> dict[str, int]: ...  # raw Present_Position
    def motor_ids(self) -> dict[str, int]: ...
    def write(self, calibration: dict[str, dict[str, int]]) -> None: ...
    def read_back(self) -> dict[str, dict[str, int]]: ...  # calibcheck.FIELDS per joint
    def close(self) -> None: ...  # without writing to a motor


class LeRobotCalibBus:
    """:class:`CalibBus` over LeRobot's bus for an SO-101 follower or leader (0.4.4 and 0.7)."""

    def __init__(self, role: str, port: str, usb_serial: str | None) -> None:
        self.role, self.port, self.usb_serial = role, port, usb_serial
        self._tmp: tempfile.TemporaryDirectory | None = None
        self._bus: Any = None

    def open(self) -> None:
        from armlab import serialports
        from armlab.config import ArmConfig
        from armlab.hw.lerobot_backend import LeRobotArm

        if mismatch := serialports.serial_mismatch(self.port, self.usb_serial):
            raise CalibrationError(f"{self.role}: {mismatch}")
        cfg = ArmConfig(
            type=f"so101_{self.role}",
            id=calibcheck.PROBE_ID,  # no file: LeRobot loads no calibration for it
            port=self.port,
            expected_voltage=(0.0, 100.0),
            usb_serial=self.usb_serial,
        )
        self._tmp = tempfile.TemporaryDirectory()
        self._bus = LeRobotArm(self.role, cfg, self._tmp.name).bus
        try:
            self._bus.connect()
        except Exception as exc:
            self.close()
            raise CalibrationError(
                f"the {self.role} arm did not answer on {self.port}: {exc}. Is its power on?"
            ) from exc

    def prepare(self) -> None:
        self._bus.disable_torque()
        if hasattr(self._bus, "set_operating_mode"):  # LeRobot 0.7
            self._bus.set_operating_mode("position")
        else:  # LeRobot 0.4.4
            from lerobot.motors.feetech import OperatingMode

            for motor in self._bus.motors:
                self._bus.write("Operating_Mode", motor, OperatingMode.POSITION.value)

    def home(self) -> dict[str, int]:
        return {m: int(v) for m, v in self._bus.set_half_turn_homings().items()}

    def positions(self) -> dict[str, int]:
        raw = self._bus.sync_read("Present_Position", normalize=False)
        return {m: int(v) for m, v in raw.items()}

    def motor_ids(self) -> dict[str, int]:
        return {name: int(m.id) for name, m in self._bus.motors.items()}

    def write(self, calibration: dict[str, dict[str, int]]) -> None:
        from lerobot.motors import MotorCalibration

        self._bus.write_calibration({m: MotorCalibration(**v) for m, v in calibration.items()})

    def read_back(self) -> dict[str, dict[str, int]]:
        motors = self._bus.read_calibration()
        return {j: {f: int(getattr(c, f)) for f in calibcheck.FIELDS} for j, c in motors.items()}

    def close(self) -> None:
        from armlab.hw import lerobot_compat

        if self._bus is not None:
            if not lerobot_compat.force_close(self._bus):  # no motor writes while closing
                raise CalibrationError("calibration port could not be closed")
            self._bus = None
        if self._tmp is not None:
            self._tmp.cleanup()
            self._tmp = None


def degrees(raw: int) -> float:
    """A raw position after homing, as degrees from the middle pose (0 at the half turn)."""
    return round((raw - HALF_TURN) * 360 / RESOLUTION, 1)


def write_file(path: Path, calibration: dict[str, dict[str, int]]) -> None:
    """Write a calibration in LeRobot's own format (indent 4, its key order), atomically."""
    keys = ("id", "drive_mode", "homing_offset", "range_min", "range_max")
    body = {joint: {k: int(values[k]) for k in keys} for joint, values in calibration.items()}
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(body, indent=4) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _same(written: dict[str, dict[str, int]], read: dict[str, dict[str, int]]) -> list[str]:
    """Joints whose motor values differ from what was written."""
    return [
        j
        for j in written
        if j not in read or any(read[j][f] != written[j][f] for f in calibcheck.FIELDS)
    ]


def write_to_motors(
    bus: CalibBus,
    calibration: dict[str, dict[str, int]],
    role: str,
    go_on: Callable[[], None] = lambda: None,
) -> dict[str, dict[str, int]]:
    """Torque off, write a calibration, read it back. Raises if the motors do not hold it.

    ``go_on`` raises when somebody stopped it. A write that began is finished: motors with half of
    a calibration would be worse."""
    go_on()
    bus.prepare()  # writing calibration registers needs the torque off: the arm goes limp
    go_on()
    bus.write(calibration)
    back = bus.read_back()
    if wrong := _same(calibration, back):
        raise CalibrationError(
            f"the {role} motors did not keep the values written ({', '.join(wrong)}); no file "
            "was changed. Check the cable and power, then try again."
        )
    return back


class Session:
    """One arm's calibration, step by step. All methods are safe to call from request threads."""

    def __init__(self, role: str, bus: CalibBus, *, poll_s: float = POLL_S) -> None:
        if role not in calibfiles.ROLES:
            raise CalibrationError(f"unknown arm {role!r}")
        self.role = role
        self._bus = bus
        self._poll_s = poll_s
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.state = "connecting"  # ready, recording, recorded, saved, cancelled, error
        self.error: str | None = None
        self.message = ""
        self.warnings: list[str] = []
        self.homing: dict[str, int] = {}
        self.ids: dict[str, int] = {}
        self.now: dict[str, int] = {}
        self.mins: dict[str, int] = {}
        self.maxes: dict[str, int] = {}
        self.result: dict[str, Any] | None = None
        self.opened = False
        self._close_failed = False
        self._close_lock = threading.Lock()

    # ------------------------------------------------------------------ steps

    def start(self, go_on: Callable[[], None] = lambda: None) -> None:
        """Open the bus, torque off, position mode. The follower goes limp here, unless ``go_on``
        raises: somebody stopped it while the bus was opened, which can take seconds."""
        try:
            self.opened = True  # even a partial open must be closed on failure
            self._bus.open()
            go_on()
            self._bus.prepare()
            self.ids = self._bus.motor_ids()
        except Exception as exc:
            self._fail(f"could not prepare the {self.role} arm: {exc}")
            raise CalibrationError(self.error or str(exc)) from exc
        with self._lock:
            self.state = "ready"
            self.message = "Put the arm in the middle pose shown, then confirm."

    def home(self) -> None:
        """The arm is in the middle pose: make it the half turn of every motor, start recording."""
        with self._lock:
            if self.state != "ready":
                raise CalibrationError(f"cannot set the middle pose now ({self.state})")
        try:
            self.homing = self._bus.home()
            start = self._valid(self._bus.positions())
        except Exception as exc:
            self._fail(f"setting the middle pose failed: {exc}")
            raise CalibrationError(self.error or str(exc)) from exc
        with self._lock:
            self.now = dict(start)
            self.mins = {j: v for j, v in start.items() if j not in FULL_TURN}
            self.maxes = dict(self.mins)
            self.state = "recording"
            self.message = "Move every joint but the wrist roll through its whole range."
        self._thread = threading.Thread(target=self._record, name="armlab-calib", daemon=True)
        self._thread.start()

    def finish(self) -> dict[str, Any]:
        """Stop recording once every joint has moved. Refuses (and keeps recording) if one has
        not."""
        with self._lock:
            if self.state != "recording":
                raise CalibrationError(f"nothing is being recorded ({self.state})")
            still = [j for j in self.mins if self.maxes[j] == self.mins[j]]
            if still:
                raise CalibrationError(
                    "these joints have not moved yet: " + ", ".join(still) + ". Move them too."
                )
        self._stop.set()
        if self._thread is not None:
            self._thread.join(2)
            if self._thread.is_alive():
                self._fail("Calibration reader did not stop.")
                raise CalibrationError(self.error or "Calibration reader did not stop.")
        with self._lock:
            if self.state != "recording":  # the recorder failed meanwhile
                raise CalibrationError(self.error or "recording stopped")
            small = [
                f"{j} ({self.maxes[j] - self.mins[j]} steps)"
                for j in self.mins
                if self.maxes[j] - self.mins[j] < MIN_RANGE
            ]
            self.warnings = (
                ["Small range, move these further if you can: " + ", ".join(small)] if small else []
            )
            self.state = "recorded"
            self.message = "Recorded. Check the ranges, then save."
            return self.status()

    def save(self, root: Path, calib_id: str, *, overwrite: bool = False) -> dict[str, Any]:
        """Back up the old file, write the motors, read them back, then write the file."""
        if not calib_id or any(c in calib_id for c in "/\\") or calib_id.startswith("."):
            raise CalibrationError(f"{calib_id!r} is not a calibration name")
        with self._lock:
            if self.state != "recorded":
                raise CalibrationError(f"record the ranges first ({self.state})")
            calibration = self.calibration()
        target = calibfiles.current_path(root, self.role, calib_id)
        if target.exists() and not overwrite:
            raise CalibrationError(
                f"{target.name} already exists: confirm to replace it (a backup is kept)"
            )
        backup = None
        try:
            if target.exists():
                stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
                backup = target.with_name(f"{target.name}.bak-{stamp}")
                shutil.copy2(target, backup)
            write_to_motors(self._bus, calibration, self.role)
            write_file(target, calibration)
            if calibcheck.load_file(target) != {
                j: {f: v[f] for f in calibcheck.FIELDS} for j, v in calibration.items()
            }:
                raise CalibrationError(f"{target} did not read back as written")
        except CalibrationError as exc:
            self._fail(str(exc))
            raise
        except Exception as exc:
            self._fail(f"saving failed: {exc}")
            raise CalibrationError(self.error or str(exc)) from exc
        self.close()
        with self._lock:
            self.state = "saved"
            self.result = {"id": calib_id, "path": str(target), "backup": str(backup or "")}
            self.message = "Saved and verified: the motors hold the new calibration."
            log.info("%s calibration %s saved to %s", self.role, calib_id, target)
            return self.status()

    def cancel(self, reason: str = "cancelled") -> None:
        """Stop, close the port, change no file (an emergency stop, a closed tab, Cancel)."""
        self._stop.set()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(1)
        self.close()
        with self._lock:
            if self.state not in ("saved", "error", "cancelled"):
                self.state = "cancelled"
                homed = bool(self.homing)
                self.message = reason + (
                    ". The motors keep the new middle pose: calibrate again, or write a "
                    "calibration file back to them, before Connect."
                    if homed
                    else "."
                )

    def close(self) -> None:
        with self._close_lock:
            if self.opened:
                try:
                    self._bus.close()
                except Exception as exc:  # noqa: BLE001 - closing a port that is already gone
                    self._close_failed = True
                    log.warning("closing the %s bus: %s", self.role, exc)
                self.opened = False

    def released(self) -> bool:
        return (
            not self.opened
            and not self._close_failed
            and (self._thread is None or not self._thread.is_alive())
        )

    # ------------------------------------------------------------------ data

    def calibration(self) -> dict[str, dict[str, int]]:
        """What will be written: LeRobot's rules (half-turn homing, full-turn wrist roll)."""
        out = {}
        for joint, motor_id in self.ids.items():
            if joint in FULL_TURN:
                low, high = 0, RESOLUTION - 1
            else:
                low, high = self.mins[joint], self.maxes[joint]
            out[joint] = {
                "id": motor_id,
                "drive_mode": 0,  # SO-101 Feetech motors, LeRobot 0.4.4 and 0.7
                "homing_offset": int(self.homing.get(joint, 0)),
                "range_min": int(low),
                "range_max": int(high),
            }
        return out

    def status(self) -> dict[str, Any]:
        joints = {}
        for j in self.now:
            entry: dict[str, Any] = {"raw": self.now[j], "deg": degrees(self.now[j])}
            if j in self.mins:
                entry |= {
                    "min": self.mins[j],
                    "max": self.maxes[j],
                    "min_deg": degrees(self.mins[j]),
                    "max_deg": degrees(self.maxes[j]),
                }
            joints[j] = entry
        return {
            "role": self.role,
            "state": self.state,
            "message": self.message,
            "error": self.error,
            "warnings": list(self.warnings),
            "homed": bool(self.homing),
            "joints": joints,
            "full_turn": list(FULL_TURN),
            "result": self.result,
        }

    # ------------------------------------------------------------------ inside

    @staticmethod
    def _valid(positions: dict[str, int]) -> dict[str, int]:
        return {j: v for j, v in positions.items() if MIN_VALID < v < MAX_VALID}

    def _record(self) -> None:
        while not self._stop.is_set():
            try:
                read = self._valid(self._bus.positions())
            except Exception as exc:  # noqa: BLE001 - one bad read is not the end (LeLab)
                log.debug("calibration read: %s", exc)
                time.sleep(self._poll_s * 4)
                continue
            with self._lock:
                for joint, value in read.items():
                    before = self.now.get(joint)
                    if (
                        joint not in FULL_TURN
                        and before is not None
                        and abs(value - before) > MAX_JUMP
                    ):
                        self._fail_locked(
                            f"{joint} jumped from {before} to {value}: the encoder wrapped. "
                            "Start again with every joint in the middle of its range."
                        )
                        break
                    self.now[joint] = value
                    if joint in self.mins:
                        self.mins[joint] = min(self.mins[joint], value)
                        self.maxes[joint] = max(self.maxes[joint], value)
                if self.state == "error":
                    break
            time.sleep(self._poll_s)
        if self.state == "error":
            self.close()

    def _fail(self, why: str) -> None:
        with self._lock:
            self._fail_locked(why)
        self._stop.set()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(1)  # the recorder must not read while the port closes
        self.close()

    def _fail_locked(self, why: str) -> None:
        self.state = "error"
        self.error = why
        self.message = why
        log.warning("%s calibration: %s", self.role, why)


class MockCalibBus:
    """Pretend motors for tests and ``armlab setup --web --mock``: every joint sweeps by itself."""

    def __init__(self, role: str, *, clock: Callable[[], float] = time.monotonic) -> None:
        self.role, self._clock = role, clock
        self.written: dict[str, dict[str, int]] = {}
        self.calls: list[str] = []
        self._t0 = clock()
        self.offsets = {j: 0 for j in JOINTS}
        self.keep_writes = True  # False: the motors "forget" what is written (a bad bus)
        self.jump_at: float | None = None  # seconds after homing when a joint wraps

    def open(self) -> None:
        self.calls.append("open")

    def prepare(self) -> None:
        self.calls.append("prepare")

    def home(self) -> dict[str, int]:
        self.calls.append("home")
        self._t0 = self._clock()
        self.offsets = {j: 100 + i for i, j in enumerate(JOINTS)}
        return dict(self.offsets)

    def positions(self) -> dict[str, int]:
        import math

        t = self._clock() - self._t0
        if self.jump_at is not None:  # still, then the elbow wraps past 4095
            wrapped = t >= self.jump_at
            return {j: (4094 if wrapped and j == "elbow_flex" else HALF_TURN) for j in JOINTS}
        # every joint swings to both sides of the middle pose within a fraction of a second
        return {
            j: int(HALF_TURN + (600 + 80 * i) * math.sin(t * (9 + 2 * i)))
            for i, j in enumerate(JOINTS)
        }

    def motor_ids(self) -> dict[str, int]:
        return {j: i + 1 for i, j in enumerate(JOINTS)}

    def write(self, calibration: dict[str, dict[str, int]]) -> None:
        self.calls.append("write")
        self.written = {j: dict(v) for j, v in calibration.items()}

    def read_back(self) -> dict[str, dict[str, int]]:
        self.calls.append("read_back")
        back = {j: {f: v[f] for f in calibcheck.FIELDS} for j, v in self.written.items()}
        if not self.keep_writes:
            back["gripper"]["range_max"] += 1
        return back

    def close(self) -> None:
        self.calls.append("close")
