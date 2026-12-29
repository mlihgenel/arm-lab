"""Start an automatic simulated test for one or two trained models: for the panel and AI apps."""

from __future__ import annotations

import json
import math
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from armlab import modelload, paths
from armlab.agent.runtime import AgentRuntime, RuntimeConflict
from armlab.config import SafetyConfig, sim_variant
from armlab.dataset_revision import commit_id, quick_status, transfer_history
from armlab.jobs import sim_exam
from armlab.jobs.manager import JobManager, Refused
from armlab.policy import POLICY_SECONDS
from armlab.recording import episodes_in, read_sidecar
from armlab.sim import scenefile, settings
from armlab.sim.scene import EXAM_FROM, MAX_SEED, SCENES
from armlab.sim.scenestore import SceneNotFound, SceneStore

DEFAULT_SECONDS = 25.0
MAX_DEFAULT_SECONDS = 60.0


class Missing(RuntimeError):
    """Something has to be installed first; the message says how."""


def _episode_seconds(root: Path, sidecar: dict[str, Any]) -> list[float]:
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


def _match_training_datasets(
    runtime: AgentRuntime, models: Sequence[str]
) -> dict[str, tuple[Path, dict[str, Any]]]:
    """Match each model's training dataset (repo_id + commit revision) against local folders.

    Never contacts Hugging Face. Only locally verified, unchanged uploads are matched."""
    known = modelload.trained()
    wanted: dict[str, tuple[str, str]] = {}
    for mid in models:
        if not isinstance(mid, str) or mid not in known:
            continue
        spec = known[mid].get("spec") or {}
        repo, rev = spec.get("dataset"), commit_id(spec.get("revision"))
        if isinstance(repo, str) and rev is not None:
            wanted[mid] = (repo, rev)
    if not wanted:
        return {}
    try:
        rows = runtime.datasets()
    except (RuntimeConflict, OSError, RuntimeError):
        return {}
    by_key: dict[tuple[str, str], tuple[Path, dict[str, Any]]] = {}
    needed = set(wanted.values())
    for row in rows:
        dataset_id = row.get("dataset_id")
        if not isinstance(dataset_id, str):
            continue
        try:
            root = runtime.dataset_path(dataset_id)
            side = read_sidecar(root)
        except (RuntimeConflict, OSError, ValueError):
            continue
        if not isinstance(side, dict) or not side:
            continue
        hub_rec = transfer_history(root, side=side).get("hub")
        if not isinstance(hub_rec, dict) or hub_rec.get("verified") is not True:
            continue
        repo, rev = hub_rec.get("repo_id"), commit_id(hub_rec.get("revision"))
        if not isinstance(repo, str) or rev is None or (repo, rev) not in needed:
            continue
        if quick_status(root, side=side, hub=hub_rec) != "uploaded":
            continue
        by_key.setdefault((repo, rev), (root, side))
    return {mid: by_key[key] for mid, key in wanted.items() if key in by_key}


def _default_seconds(matched: dict[str, tuple[Path, dict[str, Any]]]) -> float:
    """1.5x the longest episode of matched training datasets, capped at 60 s; 25 s when unknown."""
    longest = 0.0
    for root, side in matched.values():
        lengths = _episode_seconds(root, side)
        if lengths:
            longest = max(longest, max(lengths))
    if longest <= 0:
        return DEFAULT_SECONDS
    low = POLICY_SECONDS[0]
    return round(max(low, min(MAX_DEFAULT_SECONDS, longest * 1.5)), 1)


def _training_exam_seeds(
    models: Sequence[str], matched: dict[str, tuple[Path, dict[str, Any]]]
) -> dict[str, int | None]:
    """Count training episodes with ``sim.seed >= EXAM_FROM`` per model; ``None`` if unchecked."""
    counts: dict[str, int | None] = {}
    for mid in models:
        if not isinstance(mid, str):
            continue
        found = matched.get(mid)
        if found is None:
            counts[mid] = None
            continue
        root, side = found
        source = side.get("source")
        if source in ("real", "mock"):
            counts[mid] = 0
            continue
        episodes = side.get("episodes")
        expected = episodes_in(root)
        if expected is None:
            expected = side.get("episodes_saved")
        if not isinstance(episodes, list) or (type(expected) is int and expected != len(episodes)):
            counts[mid] = None
            continue
        overlap = 0
        checked = bool(episodes)
        for row in episodes:
            if not isinstance(row, dict):
                checked = False
                continue
            if row.get("source", source) in ("real", "mock"):
                continue
            sim_info = row.get("sim")
            seed = sim_info.get("seed") if isinstance(sim_info, dict) else None
            if type(seed) is not int or not 0 <= seed <= MAX_SEED:
                checked = False
            elif seed >= EXAM_FROM:
                overlap += 1
        # A known overlap must still be reported, even if other episodes could not be checked.
        counts[mid] = overlap if checked or overlap else None
    return counts


def _gripper_turn(runtime: AgentRuntime, models: Sequence[str]) -> int | None:
    """As the models learned it; None: nobody knows. A model that sees everything turned fails
    for no reason of its own, and every model of a round gets the same table."""
    known = modelload.trained()
    try:
        rows = runtime.datasets()
    except (RuntimeConflict, OSError, RuntimeError):
        rows = []
    runs = [known[mid] for mid in models if isinstance(mid, str) and mid in known]
    turns = {modelload.gripper_turn(run, rows) for run in runs} - {None}
    if len(turns) > 1:
        raise Refused(
            "These models learned with the gripper turned differently. Test them one at a time."
        )
    return turns.pop() if turns else None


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
    begin: bool = True,
    look: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Queue a ``sim_exam`` job; without ``begin`` only give what it would be given.
    ``look`` sees that just before, and may raise. Never requires a live arm to be connected."""
    if runtime.snapshot().sim_scene_trying:
        raise Refused("Keep the scene or put it back first.")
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
    matched = _match_training_datasets(runtime, models)
    chosen_seconds = _default_seconds(matched) if seconds is None else seconds
    chosen_look = sim_exam.DEFAULT_LOOK_S if look_every_s is None else look_every_s
    seen_seeds = _training_exam_seeds(models, matched)
    learned = _gripper_turn(runtime, models)
    with runtime.operation() as worker:
        device = getattr(worker, "device", None)
        if device is None:
            raise RuntimeConflict("Choose a device first.")
        device = device if device.is_sim else sim_variant(device)
        safety = getattr(worker, "safety", None)
        if not isinstance(safety, SafetyConfig):
            raise RuntimeConflict("The live safety settings are unavailable.")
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
            gripper_turn=turn["gripper_turn"] if learned is None else learned,
            port=port,
            safety=safety,
            training_exam_seeds=seen_seeds,
        )
        if not begin:
            return params
        if look is not None:
            look(params)
        return jobs.submit("sim_exam", None, params)
