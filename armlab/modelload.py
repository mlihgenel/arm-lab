"""The trained models of this computer and how one is given to the arm. A person does it on the Run
page, an AI app with a tool."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

from armlab import policymodels, recording, training
from armlab.jobs import ACTIVE
from armlab.jobs.manager import Refused

if TYPE_CHECKING:
    from armlab.agent.runtime import AgentRuntime
    from armlab.jobs.manager import JobManager
    from armlab.sim.scenefile import SceneFile


def trained() -> dict[str, dict]:
    """The finished trainings whose model was seen whole on Hugging Face, newest first."""
    return {
        run["id"]: run
        for run in training.RunStore().list()
        if run["output_state"] == "verified" and run["output_revision"]
    }


def here(run: dict) -> dict | None:
    found = policymodels.read(run["id"])
    return found if found and found["revision"] == run["output_revision"] else None


def download(jobs: JobManager, run_id: str) -> str:
    """The id of the job that brings a model here. KeyError: there is no such model."""
    run = trained()[run_id]
    for record in jobs.store.list():
        if record["kind"] == "pull_model" and record["state"] in ACTIVE:
            if (record.get("params") or {}).get("id") == run_id:
                raise Refused("This model is being downloaded already.")
    spec = run["spec"]
    params = {
        "id": run_id,
        "repo": spec["output"],
        "revision": run["output_revision"],
        "dataset": spec["dataset"],
        "dataset_revision": spec["revision"],
    }
    return jobs.submit("pull_model", None, params)["id"]


def load(
    runtime: AgentRuntime, jobs: JobManager, run_id: str, guard: Callable[[], None] | None = None
) -> None:
    """KeyError: there is no such model. ``Refused``: why it cannot be loaded."""
    if guard is not None:
        guard()
    jobs.ensure_ready()  # loading takes the processor that a recording needs
    with runtime.operation() as worker:
        if guard is not None:
            guard()
        if run_id == policymodels.PRACTICE and policymodels.has_practice(worker.device):
            model = policymodels.practice(runtime.faults)
        else:
            run = trained()[run_id]
            found = here(run)
            if found is None:
                raise Refused("Download this model first.")
            if problems := policymodels.device_problems(found, worker.device):
                raise Refused(problems[0])
            model = policymodels.runnable(run_id, run["dataset"], found)
        try:
            if guard is not None:
                guard()
            worker.set_model(model)
        except BaseException:
            model.client.close()  # nobody else knows its process
            raise


class Learned(NamedTuple):
    """Where a model learned in the simulation. None: that is not known."""

    scene: str | None = None
    changed: bool | None = None  # what is there now under this name is not the same
    what: str | None = None  # TABLE or PHYSICS


TABLE = "the table or what is on it"
PHYSICS = "only how arm-lab simulates it: the table is the same"


def _recordings(run: dict, rows: list[dict]) -> tuple[dict, dict] | None:
    """The row and the sidecar of the simulated dataset that the model learned from."""
    found = [row for row in rows if row["name"] == run.get("dataset")]
    if len(found) != 1 or found[0].get("source") != "sim":
        return None
    row = found[0]
    try:
        created = datetime.fromisoformat(row.get("created_at")).timestamp()
        trained_at = datetime.fromisoformat(run.get("created_at")).timestamp()
        if created > trained_at:
            return None  # another one with the same name
    except (TypeError, ValueError, OSError, OverflowError):
        pass  # old datasets or imported runs may not have comparable dates
    return row, recording.read_sidecar(Path(row["path"]))


def gripper_turn(run: dict, rows: list[dict]) -> int | None:
    """How the simulated gripper was turned while the model's episodes were made."""
    found = here(run)
    if found is not None and "gripper_turn" in found:
        return policymodels.known_turn(found["gripper_turn"])
    data = _recordings(run, rows)  # a model that was downloaded before this was noted
    return None if data is None else policymodels.recorded_turn(data[1])


def training_scene(
    run: dict, rows: list[dict], scene_ids: dict[str, str | None] | None = None
) -> Learned:
    """The recorded scene, and whether its identity differs from the one available now."""
    from armlab.sim import scene, scenebuild
    from armlab.sim.scenestore import SceneNotFound, SceneStore

    data = _recordings(run, rows)
    name = None if data is None else data[0].get("sim_scene")
    if data is None or not name:
        return Learned()
    side = data[1]
    merged = side.get("merged")
    parts = merged.get("sources", []) if isinstance(merged, dict) else [side]
    if (
        not isinstance(parts, list)
        or not parts
        or any(not isinstance(part, dict) or part.get("source") != "sim" for part in parts)
    ):
        return Learned()
    sims = [part["sim"] if isinstance(part.get("sim"), dict) else {} for part in parts]
    identities = [sim.get("scene_id") for sim in sims]
    scene_ids = {} if scene_ids is None else scene_ids
    if name not in scene_ids:
        try:
            table = (
                scenebuild.BuiltInTable(name)
                if name in scene.SCENES
                else scenebuild.UserTable(SceneStore().get(name))
            )
            scene_ids[name] = table.scene_id()
        except (SceneNotFound, ValueError, OSError):
            scene_ids[name] = None
    current = scene_ids[name]
    if current is None:
        return Learned(name)
    if others := [sim for sim, old in zip(sims, identities, strict=True) if old and old != current]:
        return Learned(name, True, _what_changed(name, others))
    return Learned(name, False if all(identities) else None)


def _what_changed(name: str, sims: list[dict]) -> str | None:
    from armlab.sim import scene, scenefile
    from armlab.sim.scenestore import SceneNotFound, SceneStore

    if name in scene.SCENES:
        return PHYSICS  # nobody can edit it
    try:
        now = _seen(SceneStore().get(name))
        then = [_seen(scenefile.validate(sim.get("file"))) for sim in sims]
    except (SceneNotFound, ValueError, TypeError, OSError):
        return None
    return PHYSICS if all(one == now for one in then) else TABLE


def _seen(file: SceneFile) -> dict:
    """What the arm and its cameras can notice of a scene: no titles."""
    from armlab.sim import scenefile

    content = scenefile.content(file)
    content.pop("title", None)
    content["task"] = {key: value for key, value in content["task"].items() if key != "text"}
    return content
