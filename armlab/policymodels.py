"""Trained models on this computer: what is needed to run one, and how its tries went.

``<data>/models/<training id>/`` holds the files of the model (``model/``) and ``armlab.json``: what
arm-lab read from the recordings it was trained with. That file is written last, so a folder without
it is not a model. The tries are kept elsewhere: they outlive a new download.
"""

from __future__ import annotations

import json
import logging
import math
import re
import threading
from pathlib import Path
from typing import Any

from armlab import oscompat, paths, policykinds, recording
from armlab.config import DeviceConfig
from armlab.hw.base import JOINTS
from armlab.jobs import now
from armlab.policy import PolicyClient, RunnableModel, fake_command, model_command
from armlab.policy_server import FAULTS
from armlab.sim.scene import GRIPPER_TURNS
from armlab.transfer_files import MIXED, SOURCES

log = logging.getLogger(__name__)

MANIFEST = "armlab.json"
MAX_FPS = 120
# On the mock device: moves the base to and fro, needs no download and no LeRobot.
PRACTICE = "0" * 12
_PRACTICE_START = {
    "shoulder_pan": 15.0,
    "shoulder_lift": -80.0,
    "elbow_flex": 80.0,
    "wrist_flex": 10.0,
    "wrist_roll": 0.0,
    "gripper": 14.0,
}
_tries_lock = threading.Lock()


def _checked(run_id: str) -> str:
    if not re.fullmatch(r"[0-9a-f]{12}", run_id):
        raise KeyError(run_id)
    return run_id


def folder(run_id: str) -> Path:
    return paths.data_dir() / "models" / _checked(run_id)


def weights(run_id: str) -> Path:
    return folder(run_id) / "model"


# ------------------------------------------------------------------ what the recordings say


def facts(config: dict[str, Any], data: Path) -> dict[str, Any]:
    """What it takes to run the model with this ``config.json``, from the data it was trained with
    (``meta/`` and ``data/`` are enough). ValueError: arm-lab cannot run it."""
    info = json.loads((data / "meta/info.json").read_text(encoding="utf-8"))
    policy_type = config.get("type") if isinstance(config, dict) else None
    policy = policykinds.KINDS.get(policy_type) if isinstance(policy_type, str) else None
    if policy is None:
        policy = policykinds.kind("act")
    problems = policy.dataset_problems(info) or policy.model_problems(config, info)
    if problems:
        raise ValueError(f"This model cannot run here: {problems[0]}")
    joints = [f"{joint}.pos" for joint in JOINTS]
    for name in ("observation.state", "action"):
        if info["features"][name].get("names") != joints:
            raise ValueError("This model cannot run here: it was trained with other joints")
    fps = info.get("fps")
    if isinstance(fps, bool) or not isinstance(fps, int | float) or not 1 <= fps <= MAX_FPS:
        raise ValueError("The data of this model has no usable frame rate")
    cameras = {
        name.removeprefix("observation.images."): feature["shape"][1:]
        for name, feature in config["input_features"].items()
        if name.startswith("observation.image")
    }
    return {
        "fps": fps,
        "cameras": cameras,
        "start": _start(data),
        "calibration": _calibration(data),
        "gripper_turn": recorded_turn(recording.read_sidecar(data)),
    }


def recorded_turn(side: dict[str, Any]) -> int | None:
    """How the simulated gripper sat on its wrist in the episodes, in degrees. Its camera turns
    with it and the joint values do not say so. None: real ones, unknown, or not all the same."""
    turns = {known_turn(sim.get("gripper_turn")) for sim in recorded_sims(side)}
    return turns.pop() if len(turns) == 1 else None


def recorded_sims(side: dict[str, Any]) -> list[dict[str, Any]]:
    """What each part of a dataset says of its simulation; {} for a part that says nothing."""
    merged = side.get("merged")
    parts = merged.get("sources") if isinstance(merged, dict) else [side]
    found = []
    for part in parts if isinstance(parts, list) else []:
        sim = part.get("sim") if isinstance(part, dict) and part.get("source") == "sim" else None
        found.append(sim if isinstance(sim, dict) else {})
    return found


def known_turn(value: Any) -> int | None:
    return value if type(value) is int and value in GRIPPER_TURNS else None


def _start(data: Path) -> dict[str, float]:
    """The middle of where the arm was in the first frame of each episode; in a dataset that also
    has simulated ones, of each real episode."""
    import numpy as np
    import pyarrow.parquet as pq

    wanted = _real_episodes(data)
    columns = ["observation.state", "frame_index"] + ([] if wanted is None else ["episode_index"])
    first: list[list[float]] = []
    for path in sorted((data / "data").rglob("*.parquet")):
        table = pq.ParquetFile(path).read(columns=columns)
        if wanted is not None:
            table = table.filter([e in wanted for e in table.column("episode_index").to_pylist()])
        states = table.column("observation.state").to_pylist()
        frames = table.column("frame_index").to_pylist()
        first += [state for state, frame in zip(states, frames, strict=True) if frame == 0]
    if not first or any(len(state) != len(JOINTS) for state in first):
        raise ValueError("The data of this model does not show the start of its episodes")
    middle = np.median(np.array(first, dtype=float), axis=0)
    if not np.isfinite(middle).all():
        raise ValueError("The data of this model does not show the start of its episodes")
    return dict(zip(JOINTS, map(float, middle), strict=True))


def _episode_sources(side: dict[str, Any]) -> dict[int, str]:
    rows = side.get("episodes")
    return {
        row["index"]: row["source"]
        for row in (rows if isinstance(rows, list) else [])
        if isinstance(row, dict)
        and type(row.get("index")) is int
        and isinstance(row.get("source"), str)
        and row["source"] in SOURCES
    }


def _is_mixed(side: dict[str, Any]) -> bool:
    return side.get("source") == MIXED or len(set(_episode_sources(side).values())) > 1


def _real_episodes(data: Path) -> set[int] | None:
    """The real episodes of a mixed dataset; None: all of them count. ValueError if it does not
    say which they are: simulated ones would silently move the start."""
    side = recording.read_sidecar(data)
    if not _is_mixed(side):
        return None
    found = _episode_sources(side)
    if found.keys() != set(range(recording.episodes_in(data) or 0)):
        raise ValueError("The data of this model does not say which of its episodes are real")
    return {index for index, source in found.items() if source == "real"} or None


def _calibration(data: Path) -> str | None:
    side = recording.read_sidecar(data)
    try:
        sha = side["calibration"]["follower"]
    except (KeyError, TypeError):  # recorded with another program
        sha = None
    if isinstance(sha, str) and sha:
        return sha
    if _is_mixed(side):  # the check before a run would be skipped
        raise ValueError("The data of this model does not say how the real arm was calibrated")
    return None


def write(run_id: str, found: dict[str, Any]) -> None:
    text = json.dumps(found, indent=2, ensure_ascii=False)
    oscompat.atomic_write_text(folder(run_id) / MANIFEST, text)


def read(run_id: str) -> dict[str, Any] | None:
    """What was noted at the download; None: it is not here, or not whole."""
    try:
        found = json.loads((folder(run_id) / MANIFEST).read_text(encoding="utf-8"))
        start, cameras, fps = found["start"], found["cameras"], found["fps"]
        whole = (
            start.keys() == set(JOINTS)
            and all(math.isfinite(value) for value in start.values())
            and all(len(size) == 2 for size in cameras.values())
            and 1 <= fps <= MAX_FPS
            and isinstance(found["revision"], str)
            and isinstance(found["calibration"], str | None)
            and all((weights(run_id) / name).is_file() for name in found["files"])
        )
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    return found if whole else None


# ------------------------------------------------------------------ this computer


def has_practice(device: DeviceConfig) -> bool:
    return device.robot.type == "mock"


def device_problems(found: dict[str, Any], device: DeviceConfig) -> list[str]:
    """Why the arm described by the device file cannot show this model what it learned from."""
    problems = []
    for name, (height, width) in found["cameras"].items():
        camera = device.cameras.get(name)
        if camera is None:
            problems.append(f"The model needs a camera named {name!r}")
        elif (camera.width, camera.height) != (width, height):
            problems.append(
                f"Camera {name!r} gives {camera.width}x{camera.height}, and the model learned "
                f"from {width}x{height}"
            )
    return problems


def runnable(run_id: str, name: str, found: dict[str, Any]) -> RunnableModel:
    """Start the process of a downloaded model. It loads in the background."""
    return RunnableModel(
        id=run_id,
        name=name,
        fps=float(found["fps"]),
        start=found["start"],
        calibration=found["calibration"],
        client=PolicyClient(model_command(weights(run_id))),
    )


def practice(faults: frozenset[str]) -> RunnableModel:
    fault = next(iter(sorted(faults & FAULTS)), None)
    return RunnableModel(
        id=PRACTICE,
        name="Practice model",
        fps=30.0,
        start=dict(_PRACTICE_START),
        calibration=None,
        client=PolicyClient(fake_command(fault)),
    )


# ------------------------------------------------------------------ tries


def tries_file(run_id: str) -> Path:
    return paths.state_dir() / "tries" / f"{_checked(run_id)}.json"


def _tries(run_id: str) -> list[dict[str, Any]]:
    try:
        found = json.loads(tries_file(run_id).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    if not isinstance(found, list) or not all(
        isinstance(t, dict) and isinstance(t.get("worked"), bool) for t in found
    ):
        raise ValueError("not a list of tries")
    return found


def tries(run_id: str) -> list[dict[str, Any]]:
    """The noted results, oldest first. ``target`` is "real", "sim" or "mock"; it was not kept at
    first, so an old result has "unknown"."""
    try:
        return [{"target": "unknown", **t} for t in _tries(run_id)]
    except (OSError, ValueError):
        log.warning("the tries of model %s cannot be read", run_id)
        return []


def note(
    run_id: str,
    attempt: str,
    worked: bool | None,
    seconds: float | None,
    end: str | None,
    target: str,
) -> None:
    """Keep the result of one run; a second answer for the same run replaces the first. None: the
    run does not count, so an earlier answer goes."""
    path = tries_file(run_id)
    with _tries_lock:
        try:
            known = _tries(run_id)
        except (OSError, ValueError):
            raise ValueError(f"The earlier results cannot be read: {path}") from None
        rows = [t for t in known if t.get("id") != attempt]
        if worked is not None:
            row = {"id": attempt, "worked": worked, "seconds": seconds, "end": end, "at": now()}
            rows.append({**row, "target": target})
        elif len(rows) == len(known):
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        oscompat.atomic_write_text(path, json.dumps(rows, indent=2))
