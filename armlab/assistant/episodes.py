"""Datasets that nobody has to record: the simulated arm does the task of a scene by itself, in a
job of the background. It does not move the arm on Operate."""

from __future__ import annotations

import hashlib
import json
import threading
from contextvars import ContextVar
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from armlab.agent.runtime import AgentRuntime, RuntimeConflict
from armlab.assistant.experiments import Doing, Experiments, doing
from armlab.assistant.registry import Answer, Card, Tool, ToolError, Unsure, is_agreed
from armlab.jobs import ACTIVE, DatasetBusy, mask_job
from armlab.jobs.manager import JobManager, Refused
from armlab.sim import scenefile
from armlab.sim.scenebuild import Area
from armlab.web import simepisodes

MOST = 100  # with one call
port: ContextVar[int] = ContextVar("port")  # where the agent that was asked listens
NO_JOBS = "This agent runs no jobs. A person has to start arm-lab as usual."
NO_JOB = "There is no such job. arm_status names what is running."
NOTE = (
    "It works in the background and waits while an arm is connected. Tell the person that it "
    "began, and ask job_read later: an episode takes some 10 seconds."
)
# What may be told of the result of each kind. Others only say how far they are: in them stand
# folders, destinations and approvals.
RESULTS = {
    "sim_generate": ("name", "episodes", "tries", "refused"),
    "sim_exam": ("round", "done", "total"),
}
EXAM_MESSAGES = {
    "load_failed": "The model could not be loaded. Check Activity for details.",
    "model_stopped": "The model stopped during the test. Check Activity for details.",
    "cancelled": "The test was cancelled. Check Activity for details.",
    "other": "The test failed. Check Activity for details.",
}


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Part(_Args):
    x: tuple[float, float] = Field(description="From and to, in metres ahead of the arm.")
    y: tuple[float, float] = Field(description="From and to, in metres; left of the arm is plus.")


class Make(_Args):
    scene: str = Field(description="As scene_list names it.")
    name: str = Field(description="Of the new dataset: 1 to 64 of a-z, 0-9, - and _.")
    episodes: int = Field(ge=1, le=MOST)
    variation: Literal["place", "look", "all"] = Field(
        "all",
        description="What differs: places and speed; also camera, light and colours; also "
        "friction and weight.",
    )
    area: Part | None = Field(
        None,
        description="Only for a scene of a person: the object begins in this part of its start "
        "area, for example where a model fails.",
    )
    experiment: str | None = Field(
        None, description="Its id, for a step of the experiment that a person started."
    )
    why: str | None = Field(
        None, max_length=500, description="Only in an experiment: why this step, in a sentence."
    )


class Job(_Args):
    job: str = Field(description="As episodes_generate gave it.")


def scene_now(params: dict[str, Any]) -> str | None:
    """The revision of the scene that a job would be given; None: a built-in one."""
    file = params["file"]
    return None if file is None else scenefile.revision(scenefile.validate(file))


def digest(params: dict[str, Any], but: tuple[str, ...]) -> str:
    """Of all that a job would be given, ``but`` for what differs each time."""
    kept = {name: value for name, value in params.items() if name not in but}
    return hashlib.sha256(json.dumps(kept, sort_keys=True).encode()).hexdigest()[:16]


def tools(
    runtime: AgentRuntime, jobs: JobManager | None, lab: Experiments | None = None
) -> list[Tool]:
    making = threading.Lock()

    def start(args: Make, begin: bool, step: Doing | None = None) -> dict[str, Any]:
        """The record of the job, or what it would be given."""
        if jobs is None:
            raise ToolError(NO_JOBS)
        area = None if args.area is None else Area(args.area.x, args.area.y)

        def look(params: dict[str, Any]) -> None:
            if step is None:
                is_agreed(card_of(args, params))
            else:
                step.look(params)

        with making:
            active = next(
                (
                    r
                    for r in jobs.store.list()
                    if r["kind"] == "sim_generate" and r["state"] in ACTIVE
                ),
                None,
            )
            if active is not None:
                raise ToolError(
                    f'Episode generation job "{active["id"]}" is already {active["state"]}. '
                    "Wait for it with job_read before starting another."
                )
            try:
                return simepisodes.start(
                    runtime,
                    jobs,
                    port.get(),
                    name=args.name,
                    scene=args.scene,
                    episodes=args.episodes,
                    variation=args.variation,
                    area=area,
                    begin=begin,
                    look=look,
                )
            except (
                simepisodes.Missing, ValueError, Refused, DatasetBusy, RuntimeConflict
            ) as exc:  # fmt: skip
                raise ToolError(str(exc)) from None
            except OSError as exc:
                raise (Unsure if begin else ToolError)(str(exc)) from None

    def card_of(args: Make, params: dict[str, Any]) -> Card:
        body = args.model_dump(mode="json", exclude={"experiment", "why"}) | {
            "scene_revision": scene_now(params)
        }
        body["job"] = digest(params, but=("seed", "port"))
        return Card("episodes", f'Make {args.episodes} episodes of "{args.scene}"', body)

    def card(args: Make) -> Card | None:
        if args.experiment is not None:
            return None  # a person agreed to its plan, and the plan has limits
        return card_of(args, start(args, begin=False))

    def make(args: Make) -> Answer:
        told: dict[str, Any] = {}
        if args.experiment is None:
            record = start(args, begin=True)
        else:
            about = {"episodes": args.episodes, "dataset": args.name, "why": args.why}
            with doing(lab, args.experiment, "episodes", **about) as step:
                record = start(args, True, step)
                told = step.began(record["id"])
        return Answer(
            {"job": record["id"], "episodes": args.episodes, **told, "note": NOTE},
            link=f"/#/activity/{record['id']}",
            note=f'{args.episodes} episodes of "{args.scene}" as "{args.name}"',
        )

    def read(args: Job) -> Answer:
        if jobs is None:
            raise ToolError(NO_JOBS)
        try:
            record = jobs.store.get(args.job)
        except KeyError:
            raise ToolError(NO_JOB) from None
        kind = record["kind"]
        told: dict[str, Any] = {
            "job": record["id"],
            "kind": kind,
            "state": record["state"],
            "phase": record["phase"],
            "progress": record["progress"],
        }
        if (fields := RESULTS.get(kind)) is not None:
            result = record["result"] if isinstance(record["result"], dict) else {}
            if kind == "sim_exam":
                state = record["state"]
                if state == "done":
                    done, total = result.get("done"), result.get("total")
                    message = (
                        f"{done} of {total} tries"
                        if isinstance(done, int) and isinstance(total, int)
                        else None
                    )
                elif state == "cancelled":
                    message = EXAM_MESSAGES["cancelled"]
                elif state in ("failed", "lost"):
                    error_kind = result.get("error_kind")
                    message = EXAM_MESSAGES.get(
                        error_kind if isinstance(error_kind, str) else "",
                        EXAM_MESSAGES["other"],
                    )
                else:
                    message = None
            else:
                message = record["message"]
                if isinstance(message, str):
                    message = mask_job(message, record, jobs.store.folder)
            told |= {
                "dataset": record["dataset"],
                "message": message,
                "result": {key: result[key] for key in fields if key in result} or None,
            }
        return Answer(told, link=f"/#/activity/{record['id']}")

    return [
        Tool(
            "episodes_generate",
            "Have the simulated arm do the task of a scene by itself, again and again, and record "
            "it as a new dataset. Only episodes that work are kept, and only one generation job "
            "can run at a time. Check the scene first. It answers at once with a job.",
            Make,
            "act",
            make,
            read_only=False,
            card=card,
        ),
        Tool(
            "job_read",
            "How far a job is: queued, running, done, failed, cancelled or lost. For made episodes "
            "also how many tries were kept and why others were not; for a simulation exam also its "
            "round id and how many tries are done.",
            Job,
            "look",
            read,
        ),
    ]
