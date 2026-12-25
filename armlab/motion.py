"""Smooth, bounded motions and the rest pose file (docs/architecture.md, Safety).

Pure functions + a tiny file helper, so the interpolation and clipping rules are unit-testable.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import yaml

from armlab import oscompat
from armlab.hw.base import Positions

Limits = dict[str, tuple[float, float]]


def smoothstep(x: float) -> float:
    """0..1 ease-in/ease-out (zero velocity at both ends)."""
    x = min(1.0, max(0.0, x))
    return x * x * (3 - 2 * x)


def lerp(start: Positions, target: Positions, alpha: float) -> Positions:
    return {j: start[j] + alpha * (target[j] - start[j]) for j in target if j in start}


def clip(goal: Positions, limits: Limits) -> tuple[Positions, list[str]]:
    """Clamp each joint into its limits; return the clipped goal and the joints that hit a limit."""
    out: Positions = {}
    hit: list[str] = []
    for j, v in goal.items():
        if not math.isfinite(v):  # min/max would turn NaN into the lower limit
            raise ValueError(f"joint {j} is not a number ({v})")
        lo, hi = limits.get(j, (float("-inf"), float("inf")))
        c = min(hi, max(lo, v))
        if c != v:
            hit.append(j)
        out[j] = c
    return out, hit


def limit_step(before: Positions, goal: Positions, step: float) -> Positions:
    """``goal``, with each joint at most ``step`` away from where it was sent ``before``."""
    return {
        j: min(before[j] + step, max(before[j] - step, v)) if j in before else v
        for j, v in goal.items()
    }


def move_duration(start: Positions, target: Positions, speed: float, max_s: float) -> float:
    """Time to cover the largest joint distance at ``speed`` units/s, within [0.5, max_s] s."""
    dist = max((abs(target[j] - start[j]) for j in target if j in start), default=0.0)
    return min(max_s, max(0.5, dist / max(speed, 1e-6)))


@dataclass
class Move:
    """A timed interpolation. ``target is None`` means "track the leader" (teleop approach)."""

    kind: str  # "approach" | "parking" | "by_hand" (``start``: where it was sent last)
    start: Positions
    target: Positions | None
    t0: float
    duration: float
    then: str  # "follow" | "idle" | "disconnect"

    def alpha(self, now: float) -> float:
        return smoothstep((now - self.t0) / self.duration)

    def done(self, now: float) -> bool:
        return now - self.t0 >= self.duration


@dataclass
class RestPose:
    positions: Positions
    calibration_sha256: str | None
    saved_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))

    def valid_for(self, sha: str | None) -> bool:
        return sha is not None and self.calibration_sha256 == sha


def load_rest(path: Path | None) -> RestPose | None:
    if path is None or not path.is_file():
        return None
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    try:
        pose = RestPose(
            positions={k: float(v) for k, v in data["positions"].items()},
            calibration_sha256=data.get("calibration_sha256"),
            saved_at=str(data.get("saved_at", "")),
        )
        if not all(math.isfinite(v) for v in pose.positions.values()):
            return None
        return pose
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


def save_rest(path: Path, pose: RestPose) -> None:
    data = {
        "saved_at": pose.saved_at,
        "calibration_sha256": pose.calibration_sha256,
        "positions": {k: round(v, 2) for k, v in pose.positions.items()},
    }
    header = "# Rest pose written by the agent (rest_save). Valid only with this calibration.\n"
    # Written on the worker thread: atomic, but without fsync (it can block the control loop for
    # seconds on an SD card). A power cut may lose the newest pose; the arm then just holds.
    oscompat.atomic_write_text(path, header + yaml.safe_dump(data, sort_keys=False), durable=False)
