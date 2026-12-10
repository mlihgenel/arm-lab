"""Which LeRobot releases arm-lab supports, and on which Python (docs/install.md).

Two lines are supported, because LeRobot 0.5+ needs Python 3.12 while some edge devices
(JetPack 6 on a Jetson Orin) are tied to Python 3.10:

- the 0.4 line: LeRobot 0.4.4 or newer 0.4.x, on Python 3.10 or newer,
- the 0.7 line: LeRobot 0.7.x, on Python 3.12 or newer.

``pip install 'arm-lab[lerobot]'`` picks the line from the Python version. LeRobot does not run
on Python 3.14 yet (its config parser, draccus, fails there: huggingface/lerobot#4509), so real
arms need Python 3.13 or older; the mock device and ``armlab connect`` work on any version.

Nothing here imports LeRobot: ``doctor`` and the agent use it before LeRobot is loaded.
"""

from __future__ import annotations

import importlib.metadata
import re
import sys
from dataclasses import dataclass


@dataclass(frozen=True)
class Line:
    name: str  # "0.4" | "0.7"
    min_version: tuple[int, int, int]  # inclusive
    max_version: tuple[int, int]  # exclusive (major, minor)
    min_python: tuple[int, int]
    motor_sdk_module: str  # the Feetech driver LeRobot uses on this line
    motor_sdk_pip: str


LINES = (
    Line("0.4", (0, 4, 4), (0, 5), (3, 10), "scservo_sdk", "feetech-servo-sdk"),
    Line("0.7", (0, 7, 0), (0, 8), (3, 12), "rustypot", "rustypot"),
)
MAX_PYTHON = (3, 13)  # newest Python LeRobot runs on (see the module docstring)
RECOMMENDED_PYTHON = "3.12"
INSTALL_HINT = "pip install 'arm-lab[lerobot]'"


def _release(version: str) -> tuple[int, int, int] | None:
    m = re.match(r"(\d+)\.(\d+)(?:\.(\d+))?", version)  # "0.7.0rc1" -> (0, 7, 0)
    return (int(m[1]), int(m[2]), int(m[3] or 0)) if m else None


def line_for(version: str | None) -> Line | None:
    """The supported line a LeRobot version belongs to, or None (unsupported or not installed)."""
    if not version:
        return None
    rel = _release(version)
    if rel is None:
        return None
    for line in LINES:
        if line.min_version <= rel and rel[:2] < line.max_version:
            return line
    return None


def expected_line(python: tuple[int, int] | None = None) -> Line | None:
    """The line ``arm-lab[lerobot]`` installs on this Python, or None if LeRobot cannot run."""
    py = python or sys.version_info[:2]
    if py > MAX_PYTHON:
        return None
    return LINES[1] if py >= LINES[1].min_python else LINES[0]


def installed_version() -> str | None:
    try:
        return importlib.metadata.version("lerobot")
    except importlib.metadata.PackageNotFoundError:
        return None


def supported_text() -> str:
    a, b = LINES
    return (
        f"LeRobot {a.name}.x (>= {'.'.join(map(str, a.min_version))}) on Python "
        f"{a.min_python[0]}.{a.min_python[1]}+, or LeRobot {b.name}.x on Python "
        f"{b.min_python[0]}.{b.min_python[1]}-{MAX_PYTHON[0]}.{MAX_PYTHON[1]}"
    )


def problem(version: str | None, python: tuple[int, int] | None = None) -> str | None:
    """Why this LeRobot cannot drive the arms here, or None when it can.

    Used by ``doctor`` and before the first connect, so the user gets one clear sentence
    instead of an import error from deep inside LeRobot.
    """
    py = python or sys.version_info[:2]
    if py > MAX_PYTHON:
        return (
            f"LeRobot does not run on Python {py[0]}.{py[1]} yet; use Python "
            f"{RECOMMENDED_PYTHON} (or 3.10/3.11 for the LeRobot 0.4 line) for real arms"
        )
    if version is None:
        return f"LeRobot is not installed in this Python environment: {INSTALL_HINT}"
    line = line_for(version)
    if line is None:
        return f"LeRobot {version} is not supported; supported: {supported_text()}"
    if py < line.min_python:  # pip should not allow it, but a source checkout might
        return f"LeRobot {version} needs Python {line.min_python[0]}.{line.min_python[1]}+"
    return None
