"""Start an automatic simulated exam for one or two trained models: for the panel and AI apps."""

from __future__ import annotations

import json
import math
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from armlab import modelload, paths
from armlab.agent.runtime import AgentRuntime, RuntimeConflict
from armlab.config import sim_variant
from armlab.jobs import sim_exam
from armlab.jobs.manager import JobManager, Refused
from armlab.policy import POLICY_SECONDS
from armlab.recording import read_sidecar
from armlab.sim import scenefile, settings
from armlab.sim.scene import SCENES
from armlab.sim.scenestore import SceneNotFound, SceneStore

DEFAULT_SECONDS = 25.0


class Missing(RuntimeError):
    """Something has to be installed first; the message says how."""


def _episode_seconds(root: Path) -> list[float]:
    sidecar = read_sidecar(root)
    if not isinstance(sidecar, dict):
        return []
    fps = sidecar.get("fps")
    if not (isinstance(fps, int | float) and not isinstance(fps, bool) and fps > 0):
        try:
            info = json.loads((root / "meta" / "info.json").read_text(encoding="utf-8"))
            fps = info.get("fps") if isinstance(info, dict) else None
        except (OSError, ValueError):
            fps = None
    fps_val = (
        float(fps)
        if isinstance(fps, int | float) and not isinstance(fps, bool) and fps > 0
        else None
    )
    found: list[float] = []
    for row in sidecar.get("episodes") or []:
        if not isinstance(row, dict):
            continue
        wall = row.get("wall_s")
        if (
            isinstance(wall, int | float)
            and not isinstance(wall, bool)
            and math.isfinite(wall)
            and wall > 0
        ):
            found.append(float(wall))
            continue
        frames = row.get("frames")
        if (
            fps_val is not None
            and isinstance(frames, int | float)
            and not isinstance(frames, bool)
            and frames > 0
        ):
            found.append(float(frames) / fps_val)
    return found


def _default_seconds(runtime: AgentRuntime, models: Sequence[str]) -> float:
    """1.5x the longest episode of the models' datasets, capped at 60 s; 25 s when unknown."""
    known = modelload.trained()
    wanted_names = {
        known[mid]["dataset"]
        for mid in models
        if isinstance(mid, str) and mid in known and isinstance(known[mid].get("dataset"), str)
    }
    if not wanted_names:
        return DEFAULT_SECONDS
    try:
        rows = runtime.datasets()
    except (RuntimeConflict, OSError, RuntimeError):
        return DEFAULT_SECONDS
    longest = 0.0
    for row in rows:
        if row.get("name") not in wanted_names:
            continue
        dataset_id = row.get("dataset_id")
        if not isinstance(dataset_id, str):
            continue
        try:
            root = runtime.dataset_path(dataset_id)
            lengths = _episode_seconds(root)
        except (RuntimeConflict, OSError, ValueError):
            continue
        if lengths:
            longest = max(longest, max(lengths))
    if longest <= 0:
        return DEFAULT_SECONDS
    low, high = POLICY_SECONDS
    return round(max(low, min(high, longest * 1.5)), 1)


def start(
    runtime: AgentRuntime,
    jobs: JobManager,
    port: int,
    *,
    models: Sequence[str],
    scene: str,
    places: int = 20,
    seconds: float | None = None,
    look_every_s: float | None = None,
    final: bool = False,
) -> dict[str, Any]:
    """Queue a ``sim_exam`` job. Never requires a live arm to be connected."""
    if problem := sim_exam.unavailable():
        raise Missing(problem)
    file = None
    if scene not in SCENES:
        store = SceneStore()
        try:
            file = store.get(scene)
        except SceneNotFound as exc:
            raise ValueError(str(exc)) from None
        check = store.kept_check(scenefile.revision(file))
        if check is not None and not check["ok"]:
            why = next((p.get("message", "") for p in check["problems"] if p.get("blocking")), "")
            raise Refused(
                f"The check of this scene says that its task cannot be done. {why}".strip()
            )
    chosen_seconds = _default_seconds(runtime, models) if seconds is None else seconds
    chosen_look = sim_exam.DEFAULT_LOOK_S if look_every_s is None else look_every_s
    with runtime.operation() as worker:
        device = getattr(worker, "device", None)
        if device is None:
            raise RuntimeConflict("Choose a device first.")
        device = device if device.is_sim else sim_variant(device)
        entry = runtime.entry
        turn = settings.load(None if entry is None else paths.sim_settings_file(entry))
        params = sim_exam.request(
            device,
            models=models,
            scene=scene,
            file=file,
            places=places,
            seconds=chosen_seconds,
            look_every_s=chosen_look,
            final=final,
            gripper_turn=turn["gripper_turn"],
            port=port,
        )
        return jobs.submit("sim_exam", None, params)
