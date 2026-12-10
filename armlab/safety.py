"""Pure safety evaluation: temperature and voltage thresholds from config/safety.yaml.

No I/O here, so every threshold can be tested with fake readings
(docs/architecture.md, Safety).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from armlab.config import SafetyConfig
from armlab.hw.base import Health
from armlab.protocol import FailureHint


@dataclass(frozen=True)
class SafetyEvent:
    level: Literal["warn", "stop"]
    hint: FailureHint
    message: str


def evaluate(role: str, health: Health, cfg: SafetyConfig) -> list[SafetyEvent]:
    """Return the events triggered by one health reading of one arm."""
    events: list[SafetyEvent] = []

    if health.temperature_c:
        joint, temp = max(health.temperature_c.items(), key=lambda kv: kv[1])
        if temp >= cfg.temperature_c.stop:
            events.append(
                SafetyEvent(
                    "stop",
                    FailureHint.OVERTEMP,
                    f"{role}: {joint} temperature {temp:.0f} °C "
                    f"(stop threshold {cfg.temperature_c.stop:.0f} °C)",
                )
            )
        elif temp >= cfg.temperature_c.warn:
            events.append(
                SafetyEvent(
                    "warn",
                    FailureHint.OVERTEMP,
                    f"{role}: {joint} temperature {temp:.0f} °C "
                    f"(warn threshold {cfg.temperature_c.warn:.0f} °C)",
                )
            )

    limits = cfg.voltage_v.follower if role == "follower" else cfg.voltage_v.leader
    v = health.voltage_v
    if v <= limits.stop:
        events.append(
            SafetyEvent(
                "stop",
                FailureHint.UNDERVOLT,
                f"{role}: voltage {v:.1f} V (stop threshold {limits.stop:.1f} V)",
            )
        )
    elif v <= limits.warn:
        events.append(
            SafetyEvent(
                "warn",
                FailureHint.UNDERVOLT,
                f"{role}: voltage {v:.1f} V (warn threshold {limits.warn:.1f} V)",
            )
        )
    return events


class HealthFilter:
    """Debounce safety events across consecutive health readings (docs/architecture.md, Safety).

    Why: on 2026-12-09 one corrupted serial read reported 83 °C on a servo that read 31 °C before
    and 90 s after (a real 83 °C servo cannot cool that fast), and it stopped teleop. A real
    overheat or brown-out persists, so an event must be seen in ``confirm_readings`` consecutive
    readings before it counts. Physically impossible jumps are reported as suspicious readings.
    """

    def __init__(self, cfg: SafetyConfig) -> None:
        self.cfg = cfg
        self.reset()

    def reset(self) -> None:
        self._streak: dict[tuple[str, FailureHint, str], int] = {}
        self._last: dict[str, tuple[float, Health]] = {}
        self.suspicious_total = 0
        self.suspicious_joints: dict[str, list[str]] = {}

    def update(self, role: str, health: Health, now: float) -> tuple[list[SafetyEvent], list[str]]:
        """Return (confirmed events, descriptions of suspicious readings) for one arm."""
        suspicious: list[str] = []
        joints: list[str] = []
        prev = self._last.get(role)
        if prev is not None:
            t_prev, h_prev = prev
            dt = max(now - t_prev, 1e-3)
            for joint, temp in health.temperature_c.items():
                old = h_prev.temperature_c.get(joint)
                if old is not None and abs(temp - old) / dt > self.cfg.max_temp_rate_c_per_s:
                    joints.append(joint)
                    suspicious.append(
                        f"{role}/{joint}: {old:.0f} -> {temp:.0f} °C in {dt:.1f} s (implausible)"
                    )
        self._last[role] = (now, health)
        self.suspicious_joints[role] = joints
        self.suspicious_total += len(suspicious)

        events = evaluate(role, health, self.cfg)
        seen = set()
        confirmed: list[SafetyEvent] = []
        for ev in events:
            key = (role, ev.hint, ev.level)
            seen.add(key)
            self._streak[key] = self._streak.get(key, 0) + 1
            need = (
                self.cfg.confirm_readings
                if ev.level == "stop"
                else min(2, self.cfg.confirm_readings)
            )
            if self._streak[key] >= need:
                confirmed.append(ev)
        for key in [k for k in self._streak if k[0] == role and k not in seen]:
            del self._streak[key]
        return confirmed, suspicious
