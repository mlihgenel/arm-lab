"""Simulation helpers (unit conversions, subprocess protocol)."""

from __future__ import annotations

import os
import sys
from ctypes.util import find_library
from typing import Any

CANNOT_DRAW = (
    "This computer has no screen and nothing to draw the simulation with. "
    "On Ubuntu or Debian: sudo apt install libegl1 libgl1"
)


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


def renderer(model: Any, width: int, height: int) -> Any:
    """What draws pictures of ``model``. RuntimeError, with what to do: it cannot be done here."""
    if os.environ.get("MUJOCO_GL") == "disable":  # MuJoCo fails with an AttributeError then
        raise RuntimeError(CANNOT_DRAW)
    import mujoco

    return mujoco.Renderer(model, height=height, width=width)
