"""What an app does with an experiment. A person starts it with one press on the plan; from then on
the steps need no card as long as they stay within it. Only a training always has one."""

from __future__ import annotations

import secrets
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from armlab.agent.runtime import AgentRuntime, RuntimeConflict
from armlab.assistant import advice, data, episodes
from armlab.assistant.experiments import (
    FINAL_PLACES,
    NO_MODEL,
    NONE,
    ONE,
    Experiment,
    Experiments,
    Limits,
    Measure,
    NotNow,
    Scene,
    doing,
    scene_of,
)
from armlab.assistant.proposals import plain
from armlab.assistant.registry import (
    Answer,
    Card,
    Tool,
    ToolError,
    Unsure,
    caller,
    has_agreed,
    is_agreed,
)
from armlab.jobs import DatasetBusy
from armlab.jobs.manager import JobManager, Refused
from armlab.recording import DatasetConflict
from armlab.sim import scenefile
from armlab.sim.scenestore import SceneStore
from armlab.web import simepisodes, simexam

NO_EXPERIMENT = "There is no experiment in this lab yet. experiment_propose suggests one."
LEFT = "The plan waits in the panel. Nothing has begun: a person starts it there."
BEGAN = "A person started it. Read it with experiment_read and begin the first step."
LAST = (
    "The last test began: 50 places that no model of this experiment has seen. It decides whether "
    "the goal is reached, and nothing else can be tried in this experiment."
)


UNCHECKED = (
    "There is no check of this scene as it is now, or only an old one that did not look through "
    "the gripper camera. "
    "Give what scene_read says of it to scene_check, and then suggest the experiment again."
)


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Plan(_Args):
    goal: str = Field(max_length=500, description="What the person wants, in their words.")
    scene: str = Field(description="As scene_list names it. It stays the same to the end.")
    places: int = Field(20, ge=10, le=FINAL_PLACES, description="Of each test.")
    wanted: int = Field(ge=1, description="In how many of these places it has to work.")
    episodes: int = Field(
        500,
        ge=0,
        le=500,
        description="The most that may be made in all. When the person wants a small "
        "experiment, leave this as it is unless they gave a number: more can still be made when a "
        "model fails.",
    )
    trainings: int = Field(3, ge=0, le=3, description="The most; each needs a card as well.")
    usd: float = Field(2.0, gt=0, le=2, description="The most for your own answers, in dollars.")
    days: float = Field(7, gt=0, le=7)


class Which(_Args):
    experiment: str | None = Field(None, description="Leave it out for the one that goes on.")


class Remark(_Args):
    experiment: str
    text: str = Field(max_length=500)


class Finish(_Args):
    experiment: str
    how: Literal["last_exam", "give_up"] = Field(
        description="last_exam: the best model is good enough, test it once in 50 unseen places. "
        "give_up: there is no way on within the plan."
    )
    why: str = Field(max_length=500)


class Merge(_Args):
    experiment: str
    datasets: list[str] = Field(min_length=2, max_length=10, description="Made by its steps.")
    name: str = Field(description="Of the new dataset: 1 to 64 of a-z, 0-9, - and _.")
    why: str | None = Field(None, max_length=500)


def told(one: Experiment) -> dict[str, Any]:
    """Field by field: a new one of the record does not reach an app by itself."""
    return {
        "id": one.id,
        "goal": one.goal,
        "state": one.state,
        "paused_because": one.paused,
        "end": one.end,
        "scene": one.scene.name,
        "gripper_turn": one.scene.gripper_turn,
        "places": one.measure.places,
        "to_reach": f"{one.measure.wanted} of {one.measure.places} places",
        "limits": one.limits.model_dump(),
        "left": one.left(),
        "best": None if one.best is None else one.best.model_dump(),
        "steps": [
            {
                "n": step.n,
                "kind": step.kind,
                "state": step.state,
                "why": step.why,
                "episodes": step.made if step.made is not None else step.episodes,
                "dataset": step.dataset,
                "training": step.training,
                "job": step.job,
                "result": step.result,
            }
            for step in one.steps
        ],
        "notes": [note.text for note in one.notes],
    }


def tools(runtime: AgentRuntime, jobs: JobManager | None, lab: Experiments) -> list[Tool]:
    def of(name: str) -> Experiment:
        try:
            return lab.get(name)
        except KeyError:
            raise ToolError(NONE) from None
        except ValueError:
            raise ToolError("The record of this experiment is damaged.") from None

    def link(name: str) -> str:
        return f"/#/experiments/{name}"

    # ------------------------------------------------------------------ the plan

    def plan_card(args: Plan) -> Card:
        """What a person agrees to, with the table as it is now."""
        if jobs is None:
            raise ToolError(episodes.NO_JOBS)
        current = lab.current()
        if current is not None and current.started_at is not None:
            raise ToolError(ONE)
        plain(args.goal, "Say what the person wants.")
        try:
            Measure(places=args.places, wanted=args.wanted)
        except ValueError:
            raise ToolError("wanted cannot be more than places.") from None
        try:  # what the first episodes would be given: it checks all that they need
            params = simepisodes.start(
                runtime,
                jobs,
                episodes.port.get(),
                name=f"plan-{secrets.token_hex(4)}",
                scene=args.scene,
                episodes=1,
                begin=False,
            )
        except (
            simepisodes.Missing, ValueError, Refused, DatasetBusy, RuntimeConflict, OSError
        ) as exc:  # fmt: skip
            raise ToolError(str(exc)) from None
        scene = scene_of(params)
        about = {"scene_id": scene.scene_id, "gripper_turn": scene.gripper_turn}
        warnings = []
        if params["file"] is not None:
            check = SceneStore().kept_check(scenefile.revision(scenefile.validate(params["file"])))
            if check is None or "view" not in check:
                raise ToolError(UNCHECKED)
            warnings += advice.of_scene(check, scene.gripper_turn)
        if args.trainings and (
            few := advice.few_episodes(runtime, args.episodes, scene, most=True)
        ):
            warnings.append(few)
        body = args.model_dump(mode="json") | about
        return Card("experiment", "Run an experiment", body, tuple(warnings))

    def propose(args: Plan) -> Answer:
        card = plan_card(args)
        is_agreed(card)
        body = card.body
        try:
            made = lab.plan(
                goal=plain(args.goal),
                scene=Scene(
                    name=args.scene, scene_id=body["scene_id"], gripper_turn=body["gripper_turn"]
                ),
                measure=Measure(places=args.places, wanted=args.wanted),
                limits=Limits(
                    episodes=args.episodes, trainings=args.trainings, usd=args.usd, days=args.days
                ),
                by=caller.get(),
            )
            if has_agreed():
                lab.start(made.id)
        except NotNow as exc:
            raise ToolError(str(exc)) from None
        begun = has_agreed()
        result = {"experiment": made.id, "begun": begun, "next": BEGAN if begun else LEFT}
        if card.warnings and not begun:
            result["warnings"] = [*card.warnings]
        return Answer(result, link(made.id), note=f'on "{args.scene}"')

    # ------------------------------------------------------------------ to read and to write

    def read(args: Which) -> Answer:
        if args.experiment is not None:
            one = of(args.experiment)
        else:
            rows, _ = lab.all()
            found = next((row for row in rows if row.end is None), rows[0] if rows else None)
            if found is None:
                raise ToolError(NO_EXPERIMENT)
            one = found
        return Answer(told(one), link(one.id))

    def note(args: Remark) -> Answer:
        of(args.experiment)
        lab.say(args.experiment, plain(args.text, "Say something in text."), by=caller.get())
        return Answer({"noted": True}, link(args.experiment))

    def finish(args: Finish) -> Answer:
        why = plain(args.why)
        one = of(args.experiment)
        if args.how == "give_up":
            try:
                lab.give_up(one.id)
            except NotNow as exc:
                raise ToolError(str(exc)) from None
            lab.say(one.id, why, by=caller.get())
            return Answer({"end": "not_reached"}, link(one.id))
        if jobs is None:
            raise ToolError(episodes.NO_JOBS)
        if one.best is None:
            raise ToolError(NO_MODEL)
        with doing(lab, one.id, "final_exam", why=why) as step:
            try:
                record = simexam.start(
                    runtime,
                    jobs,
                    episodes.port.get(),
                    models=[one.best.model],
                    scene=one.scene.name,
                    places=FINAL_PLACES,
                    final=True,
                    look=step.look,
                )
            except KeyError:
                raise ToolError("The best model is no longer on this computer.") from None
            except (simexam.Missing, ValueError, Refused, RuntimeConflict) as exc:
                raise ToolError(str(exc)) from None
            except OSError as exc:
                raise Unsure(str(exc)) from None
            about = step.began(record["id"])
        return Answer({"job": record["id"], **about, "next": LAST}, link(one.id))

    # ------------------------------------------------------------------ merging

    def merge(args: Merge) -> Answer:
        if jobs is None:
            raise ToolError(episodes.NO_JOBS)
        one = of(args.experiment)
        own = {
            step.dataset
            for step in one.steps
            if step.kind in ("episodes", "merge") and step.state == "done" and step.dataset
        }
        if foreign := [name for name in args.datasets if name not in own]:
            raise ToolError(f'"{foreign[0]}" was not made by a step of this experiment.')
        rows = data.listed(runtime)
        wanted = [data.one(name, rows) for name in args.datasets]
        chosen = [{key: row[key] for key in ("name", "dataset_id")} for row in wanted]
        with doing(lab, one.id, "merge", dataset=args.name, why=args.why) as step:
            try:
                with runtime.operation() as worker:
                    params = worker.job_params("merge_datasets", args.name, {"datasets": chosen})
                    step.begin(one.scene, params)
                    record = jobs.submit("merge_datasets", args.name, params)
            except (ValueError, Refused, DatasetConflict, DatasetBusy, RuntimeConflict) as exc:
                raise ToolError(str(exc)) from None
            except OSError as exc:
                raise Unsure(str(exc)) from None
            about = step.began(record["id"])
        return Answer(
            {"job": record["id"], "dataset": args.name, **about},
            f"/#/activity/{record['id']}",
            note=f'{len(chosen)} datasets as "{args.name}"',
        )

    return [
        Tool(
            "experiment_propose",
            "Suggest an experiment: from a goal to a model that reaches it in simulation, over "
            "hours or days. Say in it how many places have to work and the most it may use. A "
            "person starts it. Only one goes on at a time.",
            Plan,
            "act",
            propose,
            read_only=False,
            card=plan_card,
        ),
        Tool(
            "experiment_read",
            "The experiment that goes on: its goal, what is left of its limits, each step with "
            "its result, the best model so far, and your notes. Read it first when you are woken.",
            Which,
            "look",
            read,
        ),
        Tool(
            "experiment_note",
            "Write down what you think of a result, for the person and for yourself: you remember "
            "nothing else between two steps. It changes no result.",
            Remark,
            "act",
            note,
            read_only=False,
        ),
        Tool(
            "experiment_finish",
            "End an experiment: with the one last test of its best model in 50 unseen places, "
            "which decides whether the goal is reached, or because there is no way on.",
            Finish,
            "act",
            finish,
            read_only=False,
        ),
        Tool(
            "datasets_merge",
            "Make one new dataset of several that this experiment made, for example the first "
            "episodes and more of them where the model fails. They stay as they are. A job in the "
            "background.",
            Merge,
            "act",
            merge,
            read_only=False,
        ),
    ]
