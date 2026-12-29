"""What is kept of the simulated arm between starts: how its gripper is turned, and the scene."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from armlab import oscompat, paths
from armlab.sim.scene import DEFAULT_SCENE, GRIPPER_TURNS
from armlab.sim.scenefile import ID

log = logging.getLogger("armlab.sim.settings")


def load(path: Path | None) -> dict[str, Any]:
    """``gripper_turn`` and ``scene``; the default for each that has no usable value.
    Whether there is still a scene with that name shows when it is used."""
    try:
        saved = json.loads(path.read_text(encoding="utf-8")) if path else {}
        if not isinstance(saved, dict):
            raise ValueError("not an object")
    except FileNotFoundError:
        saved = {}
    except (OSError, ValueError) as exc:
        log.warning("simulation settings not read (%s): %s", path, exc)
        saved = {}
    turn, scene = saved.get("gripper_turn"), saved.get("scene")
    return {
        "gripper_turn": turn if type(turn) is int and turn in GRIPPER_TURNS else 0,
        "scene": scene if isinstance(scene, str) and ID.fullmatch(scene) else DEFAULT_SCENE,
    }


def gripper_turn(entry: paths.DeviceEntry | None) -> int:
    """How the gripper of the simulated arm of this device is turned."""
    return load(None if entry is None else paths.sim_settings_file(entry))["gripper_turn"]


def save(path: Path, **changes: Any) -> None:
    """Change some of the settings. OSError: not saved."""
    text = json.dumps({**load(path), **changes}) + "\n"
    # not durable: a sync could block the control loop
    oscompat.atomic_write_text(path, text, durable=False)
