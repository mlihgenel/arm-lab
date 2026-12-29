"""Test one or two trained models automatically in simulation, in a background job.

It never moves the live arm on Operate, never accepts a seed or final=True, and only one exam job
can be active at a time."""

from __future__ import annotations

import threading
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from armlab.agent.runtime import AgentRuntime, RuntimeConflict
from armlab.assistant import episodes
from armlab.assistant.experiments import Doing, Experiment, Experiments, doing
from armlab.assistant.proposals import named_model
from armlab.assistant.registry import Answer, Card, Tool, ToolError, Unsure, is_agreed
from armlab.jobs import ACTIVE
from armlab.jobs.manager import JobManager, Refused
from armlab.jobs.sim_exam import MAX_MODELS, MAX_PLACES
from armlab.web import simexam

NOTE = (
    "It works in the background, waits while an arm is connected, and does not move the arm on "
    "Operate. Tell the person that it began, ask job_read later, and then read model_results. "
    "Results in simulation say nothing about the real arm."
)


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


def as_planned(args: Exam, one: Experiment) -> Exam:
    """So that every result of an experiment can be compared with the one before."""
    places = one.measure.places
    if "places" in args.model_fields_set and args.places != places:
        raise ToolError(f"Every test of this experiment has {places} places.")
    if one.best is not None and one.best.model not in args.models:
        raise ToolError(
            f'Test it together with the best model so far, "{one.best.model}": only the same '
            "places in the same round tell which one is better."
        )
    return args.model_copy(update={"places": places})


class Exam(_Args):
    models: list[str] = Field(
        min_length=1,
        max_length=MAX_MODELS,
        description="One or two downloaded model ids from training_list / model_results.",
    )
    scene: str = Field(description="As scene_list names it.")
    places: int = Field(
        default=20,
        ge=1,
        le=MAX_PLACES,
        description="How many starting places each model is tried on (default 20).",
    )
    experiment: str | None = Field(
        None, description="Its id, for a step of the experiment that a person started."
    )
    why: str | None = Field(
        None, max_length=500, description="Only in an experiment: why this step, in a sentence."
    )


def tools(
    runtime: AgentRuntime, jobs: JobManager | None, lab: Experiments | None = None
) -> list[Tool]:
    testing = threading.Lock()

    def start(args: Exam, begin: bool, step: Doing | None = None) -> dict[str, Any]:
        def look(params: dict[str, Any]) -> None:
            if step is None:
                is_agreed(card_of(args, params))
            else:
                step.look(params)

        if jobs is None:
            raise ToolError(episodes.NO_JOBS)
        with testing:
            active = next(
                (r for r in jobs.store.list() if r["kind"] == "sim_exam" and r["state"] in ACTIVE),
                None,
            )
            if active is not None:
                raise ToolError(
                    f'Simulation test job "{active["id"]}" is already {active["state"]}. '
                    "Wait for it with job_read before starting another."
                )
            try:
                return simexam.start(
                    runtime,
                    jobs,
                    episodes.port.get(),
                    models=args.models,
                    scene=args.scene,
                    places=args.places,
                    final=False,
                    begin=begin,
                    look=look,
                )
            except KeyError as exc:
                missing = "model" if str(exc.args[0]).startswith("model ") else "item"
                raise ToolError(f"There is no such {missing}.") from None
            except (
                simexam.Missing, ValueError, Refused, RuntimeConflict
            ) as exc:  # fmt: skip
                raise ToolError(str(exc)) from None
            except OSError as exc:
                raise (Unsure if begin else ToolError)(str(exc)) from None

    def card_of(args: Exam, params: dict[str, Any]) -> Card:
        body = args.model_dump(mode="json", exclude={"experiment", "why"}) | {
            "scene_revision": episodes.scene_now(params)
        }
        body["job"] = episodes.digest(params, but=("port",))
        names = [named_model(one) for one in args.models]
        if len(set(names)) < len(names):  # then only the ids tell them apart
            names = [f"{name} [{one}]" for name, one in zip(names, args.models, strict=True)]
        return Card("exam", f'Test {" and ".join(names)} on "{args.scene}"', body)

    def card(args: Exam) -> Card | None:
        if args.experiment is not None:
            return None  # a person agreed to its plan, and the plan has limits
        return card_of(args, start(args, begin=False))

    def model_exam(args: Exam) -> Answer:
        told: dict[str, Any] = {}
        if args.experiment is None:
            record = start(args, begin=True)
        else:
            with doing(lab, args.experiment, "exam", why=args.why) as step:
                args = as_planned(args, step.one)
                record = start(args, True, step)
                told = step.began(record["id"])
        return Answer(
            {
                "job": record["id"],
                "models": args.models,
                "scene": args.scene,
                "places": args.places,
                **told,
                "note": NOTE,
            },
            link=f"/#/activity/{record['id']}",
            note=f'{len(args.models)} model(s) on "{args.scene}" ({args.places} places)',
        )

    return [
        Tool(
            "model_exam",
            "Test one or two downloaded trained models automatically in a simulated scene across "
            "many starting places, in a background job. It does not move the arm on Operate, waits "
            "while an arm is connected, and only one exam can run at a time. Answers at once with "
            "a job id; use job_read to follow it and model_results for the finished round. "
            "Simulated results do not tell whether a model works on the real arm.",
            Exam,
            "act",
            model_exam,
            read_only=False,
            card=card,
        ),
    ]
