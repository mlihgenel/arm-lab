"""Backend interfaces used by the worker (docs/architecture.md).

Rules:
- Only the HardwareWorker thread calls these methods.
- No LeRobot imports here; real backend imports LeRobot lazily inside its own functions.
- Calibration must never prompt (``input()``); mismatches are reported, not fixed silently.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    import numpy as np

JOINTS: tuple[str, ...] = (
    "shoulder_pan",
    "shoulder_lift",
    "elbow_flex",
    "wrist_flex",
    "wrist_roll",
    "gripper",
)

# joint name -> LeRobot value: body joints in degrees from the middle of the calibrated range
# (LeRobot's SO-101 default, use_degrees=True), gripper 0..100.
Positions = dict[str, float]

TICKS_PER_TURN = 4096  # STS3215 encoder resolution
_DEG_PER_TICK = 360.0 / (TICKS_PER_TURN - 1)  # LeRobot divides by resolution - 1


def limits_from_ranges(
    ranges: dict[str, tuple[int, int]], margin_deg: float
) -> dict[str, tuple[float, float]]:
    """Convert raw calibration ranges to joint limits shrunk by ``margin_deg`` on each side.

    Same units as ``Positions``: body joints in degrees around the middle of the range (LeRobot's
    DEGREES mode), the gripper 0..100 (RANGE_0_100). A joint is never shrunk by more than a
    quarter of its range on either side.
    """
    margin_ticks = margin_deg / 360.0 * TICKS_PER_TURN
    out: dict[str, tuple[float, float]] = {}
    for joint, (rmin, rmax) in ranges.items():
        span = max(1, rmax - rmin)
        frac = min(0.25, margin_ticks / span)
        if joint == "gripper":
            out[joint] = (100.0 * frac, 100.0 * (1 - frac))
        else:
            half = span / 2 * _DEG_PER_TICK
            edge = half - 2 * half * frac
            out[joint] = (-edge, edge)
    return out


@dataclass
class Health:
    voltage_v: float
    temperature_c: dict[str, float] = field(default_factory=dict)


@dataclass
class CalibrationInfo:
    calibration_id: str | None
    match: bool
    sha256: str | None
    # joint -> {"field": (file_value, motor_value)} for fields that differ
    diff: dict[str, dict[str, tuple[int, int]]] = field(default_factory=dict)


class ArmBackend(Protocol):
    role: str  # "follower" | "leader"

    def connect(self) -> None:
        """Open the bus. Must not calibrate or prompt. May raise ConnectionError."""

    def disconnect(self, *, torque_off: bool) -> None: ...

    def calibration(self) -> CalibrationInfo:
        """Compare calibration file against the values stored in the motors."""

    def write_calibration(self) -> None:
        """Write the calibration file values to the motors (explicit user action only)."""

    def read_positions(self) -> Positions: ...

    def observe(self) -> dict:
        """Follower only: one recording observation (``"<joint>.pos"`` values + camera images)."""

    def write_goal(self, action: Positions) -> Positions:
        """Send a goal; return what was actually sent (after clipping)."""

    def read_health(self) -> Health: ...

    def joint_limits(self, margin_deg: float) -> dict[str, tuple[float, float]]:
        """Safe normalised range per joint: calibration range shrunk by ``margin_deg``."""

    def hold(self) -> None:
        """Goal := Present, torque stays on."""

    def torque(self, on: bool) -> None: ...


OBS_MAX_FRAME_AGE_MS = 200


class CameraFrameError(TimeoutError):
    """A recording observation got no fresh frame from one camera; ``camera`` names it."""

    def __init__(self, message: str, camera: str | None = None) -> None:
        super().__init__(message)
        self.camera = camera


class CameraBackend(Protocol):
    """Timestamps are ``time.perf_counter()`` values: the clock LeRobot's cameras stamp frames
    with, and the one the worker schedules its loop on. (``time.monotonic()`` ticks in 15.6 ms
    steps on Windows before Python 3.13; on Linux and macOS the two are the same clock.)"""

    def connect(self) -> None: ...

    def latest_timestamp(self) -> float | None:
        """Timestamp of the last capture, even if it has since gone stale."""

    def read_latest(self, max_age_ms: float) -> tuple[np.ndarray, float]:
        """Non-blocking peek at the newest frame -> (RGB uint8 HxWx3, timestamp).

        Raises TimeoutError if no frame newer than ``max_age_ms`` exists.
        """

    def disconnect(self) -> None: ...
