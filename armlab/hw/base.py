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

Positions = dict[str, float]  # joint name -> LeRobot-normalised value (-100..100, gripper 0..100)

TICKS_PER_TURN = 4096  # STS3215 encoder resolution


def limits_from_ranges(
    ranges: dict[str, tuple[int, int]], margin_deg: float
) -> dict[str, tuple[float, float]]:
    """Convert raw calibration ranges to normalised limits shrunk by ``margin_deg`` on each side.

    Body joints use LeRobot's RANGE_M100_100 (range_min..range_max -> -100..100), the gripper
    RANGE_0_100 (-> 0..100).
    """
    margin_ticks = margin_deg / 360.0 * TICKS_PER_TURN
    out: dict[str, tuple[float, float]] = {}
    for joint, (rmin, rmax) in ranges.items():
        span = max(1, rmax - rmin)
        frac = min(0.25, margin_ticks / span)  # never shrink a joint by more than a quarter
        if joint == "gripper":
            out[joint] = (100.0 * frac, 100.0 * (1 - frac))
        else:
            out[joint] = (-100.0 + 200.0 * frac, 100.0 - 200.0 * frac)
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
