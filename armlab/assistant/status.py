"""Tools that look at the arm and the lab, and Stop."""

from __future__ import annotations

import asyncio
import uuid
from typing import TYPE_CHECKING, Any

from armlab import training
from armlab.assistant.registry import Answer, NoArgs, Tool, ToolError
from armlab.protocol import Ack, State, StatusSnapshot
from armlab.sim.scenestore import SceneStore

if TYPE_CHECKING:
    from armlab.agent.runtime import AgentRuntime
    from armlab.jobs.manager import JobManager

STOP_S = 2.0
NO_STOP = (  # The panel shows these words too: the assistant may be gone before it can say them.
    "arm-lab did not confirm the stop. The person must press E-STOP in the panel (space bar) "
    "or cut the power of the arm now."
)
JOBS = {
    "import_hub": "Downloading a dataset from Hugging Face",
    "import_folder": "Adding a dataset from a folder",
    "pull_model": "Downloading a trained model",
    "delete_episodes": "Deleting episodes from {}",
    "merge_datasets": "Merging datasets into {}",
    "hub_push": "Sending {} to Hugging Face",
    "ssh_send": "Copying {} to another computer",
    "sim_generate": "Generating simulated episodes for {}",
    "sim_exam": "Testing a model in simulation",
}


def _activity(snap: StatusSnapshot) -> str | None:
    if snap.assistant.moving is not None:
        return "an AI app moves the simulated arm"
    if snap.mode == "setup":
        return "the setup is open in the panel"
    if snap.state in (State.RECORDING, State.RESETTING, State.SAVING):
        name = f' "{snap.job.dataset}"' if snap.job.dataset else ""
        return f"recording{name}" + (f" ({snap.job.phase})" if snap.job.phase else "")
    return {
        State.TELEOP: "following the leader arm",
        State.REPLAY: "playing a recorded episode",
        State.PARKING: "moving to a saved position",
        State.POLICY: "a trained model moves the arm",  # which one: a blind round hides it
    }.get(snap.state)


def _message(snap: StatusSnapshot) -> str | None:
    if snap.worker_stale:
        return "The control loop does not answer. A person has to look at the arm."
    message = snap.message
    for name in filter(None, (snap.policy.name, snap.policy.model)):  # a blind round hides them
        message = message and message.replace(name, "the model")
    return message


def _status(snap: StatusSnapshot) -> dict[str, Any]:
    temperatures = [value for arm in snap.temp_c.values() for value in arm.values()]
    return {
        "target": "demo" if snap.mock else "simulated" if snap.sim else "real",
        "state": snap.state.value,
        "message": _message(snap),
        "activity": _activity(snap),
        "hottest_c": max(temperatures, default=None),
        "voltage_v": {arm: volts for arm, volts in snap.voltage_v.items() if volts is not None},
        "cameras": [
            {"name": name, "ready": camera.ready, "problem": camera.problem}
            for name, camera in snap.cameras.items()
        ],
        "scene": snap.sim_scene,
        "object_in_place": snap.sim_success,
    }


def _running(jobs: JobManager | None, runs: list[dict[str, Any]]) -> list[str]:
    told = [
        JOBS.get(job["kind"], "Working on {}").format(f'"{job["dataset"]}"')
        for job in (jobs.store.list() if jobs is not None else [])
        if job["state"] in ("queued", "running")
    ]
    for run in runs:
        if run["state"] not in training.FINISHED:
            step = f", step {run['step']} of {run['spec']['steps']}" if run.get("step") else ""
            told.append(f'Training "{run["dataset"]}"{step}')
    return told


def tools(runtime: AgentRuntime, jobs: JobManager | None) -> list[Tool]:
    def arm_status(args: NoArgs) -> Answer:
        return Answer(_status(runtime.snapshot()), link="/#/operate")

    def lab_overview(args: NoArgs) -> Answer:
        snap, runs = runtime.snapshot(), training.RunStore().list()
        busy = snap.mode == "setup" or snap.transitioning  # the datasets are not looked at then
        rows = [] if busy else runtime.datasets()
        episodes = [row.get("episodes") for row in rows]
        ready = [run for run in runs if run["output_state"] == "verified"]
        found = {
            "datasets": None if busy else len(rows),
            "episodes": None if busy else sum(n for n in episodes if isinstance(n, int)),
            "models_ready": len(ready),
            "scenes": sum(row.problem is None for row in SceneStore().list()),
            "running": _running(jobs, runs),
            "free_disk_gb": snap.host.disk_free_gb,
            "note": "The setup is open or the arm is being changed: the datasets are not known now."
            if busy
            else None,
        }
        return Answer(found, link="/#/home")

    async def arm_stop(args: NoArgs) -> Answer:
        future = asyncio.wrap_future(runtime.request_stop(uuid.uuid4().hex, person=False))
        # Not cancelled when it takes long: a stop that was asked for stays asked for.
        done, _ = await asyncio.wait({future}, timeout=STOP_S)
        if not done or future.cancelled() or future.exception() is not None:
            raise ToolError(NO_STOP)
        if not isinstance(future.result(), Ack):
            raise ToolError(NO_STOP)
        return Answer({"stopped": True, "state": runtime.snapshot().state.value}, "/#/operate")

    return [
        Tool(
            "arm_status",
            "How the arm is now: real, simulated or demo, what it is doing, a message about "
            "problems, the hottest motor, the supply voltage, whether the cameras give pictures, "
            "and in the simulation the scene and whether the object is in its place.",
            NoArgs,
            "look",
            arm_status,
        ),
        Tool(
            "lab_overview",
            "What this lab has: how many datasets, recorded episodes, trained models that are "
            "ready and simulated scenes, what is running now, and the free disk space. Background "
            "episode generation and simulation tests do not move the arm on Operate.",
            NoArgs,
            "look",
            lab_overview,
        ),
        Tool(
            "arm_stop",
            "Stop every movement now, also a recording or a trained model. The arm holds still "
            "where it is. Always allowed. This is not the emergency stop. A take that a person is "
            "recording is discarded: only call this when somebody wants a stop or for what you "
            "began.",
            NoArgs,
            "look",
            arm_stop,
            read_only=False,
            idempotent=True,
            unlimited=True,
        ),
    ]
