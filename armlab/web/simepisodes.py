"""Start making episodes of a simulated scene: for the Scenes page and for an AI app."""

from __future__ import annotations

import itertools
import random
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from armlab import dataset_import, paths
from armlab.agent.runtime import AgentRuntime, RuntimeConflict
from armlab.config import sim_variant
from armlab.jobs import sim_generate
from armlab.jobs.manager import JobManager, Refused
from armlab.sim import scenefile, settings
from armlab.sim.scene import EXAM_FROM, SCENES
from armlab.sim.scenebuild import Area
from armlab.sim.scenestore import SceneNotFound, SceneStore


class Missing(RuntimeError):
    """Something has to be installed first; the message says how."""


def _free(root: Path, name: str) -> str:
    base = re.sub(r"-\d+$", "", name)[:58]
    return next(
        wanted for n in itertools.count(2) if not (root / (wanted := f"{base}-{n}")).exists()
    )


def start(
    runtime: AgentRuntime,
    jobs: JobManager,
    port: int,
    *,
    name: str,
    scene: str,
    episodes: int,
    variation: str = "all",
    seed: int | None = None,
    area: Area | None = None,
    begin: bool = True,
    look: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """The record of the job; without ``begin`` only what it would be given. ``ValueError``: this
    cannot be made; ``Refused``: not now, or not under this name. ``port``: where this agent
    listens. ``look`` sees what the job is given just before it begins, and may raise."""
    if runtime.snapshot().sim_scene_trying:
        raise Refused("Keep the scene or put it back first.")
    if problem := sim_generate.unavailable():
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
    if seed is None:
        most = EXAM_FROM - sim_generate.TRIES * sim_generate.MAX_EPISODES
        seed = random.SystemRandom().randint(0, most)
    with runtime.operation() as worker:
        device = getattr(worker, "device", None)
        if device is None:
            raise RuntimeConflict("Choose a device first.")
        device = device if device.is_sim else sim_variant(device)
        entry = runtime.entry
        turn = settings.load(None if entry is None else paths.sim_settings_file(entry))
        try:
            params = sim_generate.request(
                device,
                name=name,
                scene=scene,
                file=file,
                episodes=episodes,
                variation=variation,
                seed=seed,
                gripper_turn=turn["gripper_turn"],
                port=port,
                area=area,
            )
        except ValueError as exc:
            if str(exc) == dataset_import.TAKEN:
                root = Path(device.datasets.write_root).expanduser()
                raise Refused(
                    f'There is a dataset "{name}" already. "{_free(root, name)}" is free.'
                ) from None
            raise
        if not begin:
            return params
        if look is not None:
            look(params)
        return jobs.submit("sim_generate", name, params)
