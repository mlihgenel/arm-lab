"""Pure unit conversions between arm units (degrees / 0..100) and radians.

Matches ``armlab/web/static/js/arm3d/mapping.mjs``: body joints are degrees around the middle
of the range, the gripper is 0 (closed) .. 100 (open) across the model's joint limits, with no
default offset or inversion.
"""

from __future__ import annotations

import math
from collections.abc import Mapping

from armlab.hw.base import JOINTS, Positions

DEFAULT_LIMITS_RAD: dict[str, tuple[float, float]] = {
    "shoulder_pan": (-1.91986, 1.91986),
    "shoulder_lift": (-1.74533, 1.74533),
    "elbow_flex": (-1.69, 1.69),
    "wrist_flex": (-1.65806, 1.65806),
    "wrist_roll": (-2.74385, 2.84121),
    "gripper": (-0.17453, 1.74533),
}


def _finite(value: float, joint: str) -> float:
    v = float(value)
    if not math.isfinite(v):
        raise ValueError(f"{joint}: expected a finite number, got {value!r}")
    return v


def to_radians(joint: str, value: float, limits: tuple[float, float]) -> float:
    """Convert one joint value from arm units (degrees or 0..100) to radians."""
    v = _finite(value, joint)
    if joint == "gripper":
        lo, hi = limits
        open_frac = min(100.0, max(0.0, v)) / 100.0
        return lo + open_frac * (hi - lo)
    return math.radians(v)


def from_radians(joint: str, rad: float, limits: tuple[float, float]) -> float:
    """Convert one joint angle from radians to arm units (degrees or 0..100)."""
    r = _finite(rad, joint)
    if joint == "gripper":
        lo, hi = limits
        span = hi - lo
        if span <= 0.0:
            return 0.0
        return min(100.0, max(0.0, (r - lo) / span * 100.0))
    return math.degrees(r)


def positions_to_radians(
    positions: Mapping[str, float],
    limits: Mapping[str, tuple[float, float]],
) -> dict[str, float]:
    """Convert a dict of arm-unit positions to radians for known joints."""
    return {
        j: to_radians(j, positions[j], limits[j]) for j in JOINTS if j in positions and j in limits
    }


def radians_to_positions(
    radians: Mapping[str, float],
    limits: Mapping[str, tuple[float, float]],
) -> Positions:
    """Convert a dict of joint angles in radians to arm units."""
    return {
        j: from_radians(j, radians[j], limits[j]) for j in JOINTS if j in radians and j in limits
    }


def limits_to_arm_units(
    limits_rad: Mapping[str, tuple[float, float]],
    margin_deg: float,
) -> dict[str, tuple[float, float]]:
    """Convert model limits in radians to arm units shrunk by ``margin_deg`` on each side."""
    margin_rad = math.radians(max(0.0, float(margin_deg)))
    out: dict[str, tuple[float, float]] = {}
    for joint, (lo, hi) in limits_rad.items():
        span = max(1e-9, hi - lo)
        frac = min(0.25, margin_rad / span)
        if joint == "gripper":
            out[joint] = (100.0 * frac, 100.0 * (1.0 - frac))
        else:
            lo_deg = math.degrees(lo)
            hi_deg = math.degrees(hi)
            shrink = min(max(0.0, float(margin_deg)), (hi_deg - lo_deg) * 0.25)
            out[joint] = (lo_deg + shrink, hi_deg - shrink)
    return out
