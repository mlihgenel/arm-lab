"""Simulation helpers (unit conversions, subprocess protocol)."""

from __future__ import annotations

import os
import sys
from ctypes.util import find_library


def way_to_draw() -> str | None:
    """What ``MUJOCO_GL`` has to be, or None when MuJoCo finds a way by itself.

    On Linux it opens a hidden window to draw in. Without a screen, such as over SSH, that does not
    fail: it ends the process, and the simulated arm with it.
    """
    if sys.platform != "linux" or os.environ.get("MUJOCO_GL"):
        return None
    if os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
        return None
    if find_library("EGL"):
        return "egl"
    return "osmesa" if find_library("OSMesa") else "disable"


# MuJoCo reads it as it is imported, which every module here does after this one.
if _way := way_to_draw():
    os.environ["MUJOCO_GL"] = _way
