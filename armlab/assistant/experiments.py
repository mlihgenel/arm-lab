"""The record of an experiment: from a goal to a model that reaches it, or not.

``<state>/assistant/experiments/<id>.json`` is the memory of it: an app that forgets everything
between two steps goes on from here, also after a restart. The code counts and decides; an app only
writes ``why`` and ``notes``. Every change is made under one lock from what is on the disk then, so
two that come at once never pass a limit together."""

from __future__ import annotations

import contextlib
import json
import logging
import re
import secrets
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator

from armlab import evaluation, oscompat
from armlab.assistant.chats import How
from armlab.assistant.registry import ToolError, Unsure
from armlab.assistant.spending import is_sum
from armlab.jobs import _file_lock

log = logging.getLogger(__name__)

DAY_S = 86_400
ERRORS = 3  # in a row, and a person has to look
FINAL_PLACES = 50
MOST_NOTES = 200
AGAIN_S = (60, 300, 900)  # after a wake that did not come to its end
MOST_AT_ONCE = 100  # episodes of one step

IDLE = "idle"  # the event that reminds an app which neither began anything nor ended it
Kind = Literal["episodes", "merge", "training", "exam", "final_exam"]
StepState = Literal["asked", "running", "done", "failed", "declined"]
Over = Literal["done", "failed", "declined"]
State = Literal["planned", "working", "waiting_job", "waiting_person", "paused", "ended"]
Pause = Literal["stopped", "estop", "limit", "errors", "scene", "provider", "idle"]
End = Literal["reached", "not_reached", "stopped"]
Words = Annotated[str, Field(max_length=500)]
_SCORES = TypeAdapter(dict[str, tuple[int, int]])  # model: worked, of how many places

NOT_STARTED = "A person has to start this experiment first."
PAUSED = "This experiment is paused. A person lets it go on in the panel."
OVER = "This experiment is over. Suggest a new one to go on."
ONE = "There is an experiment already, and only one at a time. A person ends it in the panel."
CARD = "A training of this experiment waits for the person already."
LATE = "The time of this experiment is over. A person decides in the panel how it goes on."
DAMAGED = "The record of an experiment is damaged. A person puts it aside in the panel first."
NO_STEP = "This card is no step of its experiment that waits. Ask the assistant for it again."
LAST = "The last exam of this experiment began: nothing else is tried in it."
NO_MODEL = "This experiment has no model yet that an exam found to be the best one."
NONE = "There is no such experiment. experiment_read names the one that goes on."
OTHER_SCENE = (
    "The scene or the turn of the gripper changed. Results before and after cannot be compared, so "
    "the experiment is paused."
)


class NotNow(RuntimeError):
    """The message says why, for an app and for a person."""


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Scene(evaluation.Scene):
    """The table of all its steps, and how the gripper with its camera is turned."""


class Measure(_Strict):
    places: int = Field(20, ge=10, le=FINAL_PLACES)
    wanted: int = Field(ge=1)

    @model_validator(mode="after")
    def _can_be_reached(self) -> Measure:
        if self.wanted > self.places:
            raise ValueError("more successes than places")
        return self


class Limits(_Strict):
    """The most that an app can plan. A person agrees to all of it with one press."""

    episodes: int = Field(500, ge=0, le=500)
    trainings: int = Field(3, ge=0, le=3)
    usd: float = Field(2.0, ge=0, le=2)  # for the model of the app, not for trainings
    days: float = Field(7, gt=0, le=7)


class Step(_Strict):
    n: int = Field(ge=1)
    kind: Kind
    state: StepState
    began_at: float
    ended_at: float | None = None
    episodes: int | None = Field(None, ge=0)  # put aside
    made: int | None = Field(None, ge=0)
    card: str | None = None
    chat: str | None = None  # where the card is
    job: str | None = None
    dataset: str | None = None
    training: str | None = None
    result: dict[str, Any] | None = None  # by the code
    why: Words | None = None  # by the app

    @property
    def gave_up(self) -> bool:
        """Its job was never seen. It may come yet."""
        return self.state == "failed" and self.job is None and self.result == {"job": None}

    @property
    def unpaid(self) -> bool:
        """As far as it is known here; its card says more."""
        return self.state in ("asked", "running") and self.training is None


class Note(_Strict):
    at: float
    by: str
    text: Words


class Best(_Strict):
    model: str
    worked: int
    total: int
    round: str | None = None


class Experiment(_Strict):
    v: Literal[1]
    id: str = Field(pattern=evaluation.ID)
    goal: Words
    by: str
    scene: Scene
    measure: Measure
    limits: Limits
    created_at: float
    started_at: float | None = None
    ended_at: float | None = None
    end: End | None = None
    paused: Pause | None = None
    looked: int = Field(0, ge=0)  # the last step that a person let it go on after
    steps: list[Step] = Field(default_factory=list)
    notes: list[Note] = Field(default_factory=list)
    best: Best | None = None
    events: list[str] = Field(default_factory=list)  # that the app has not heard of
    wakes: int = Field(0, ge=0)  # that did not come to their end, in a row
    wake_at: float | None = None  # not before
    reminded: bool = False
    paid: float = Field(0, ge=0)  # dollars, of requests that were answered
    held: dict[str, Annotated[float, Field(ge=0)]] = Field(default_factory=dict)  # of the others

    @model_validator(mode="after")
    def _each_step_once(self) -> Experiment:
        if len({step.n for step in self.steps}) < len(self.steps):
            raise ValueError("two steps of one number")
        return self

    @property
    def state(self) -> State:
        if self.end is not None:
            return "ended"
        if self.started_at is None:
            return "planned"
        if self.paused is not None:
            return "paused"
        open_ = {step.state for step in self.steps}
        if "running" in open_:
            return "waiting_job"
        return "waiting_person" if "asked" in open_ else "working"

    def left(self) -> dict[str, float]:
        made = sum(
            step.episodes or 0 if step.made is None else step.made
            for step in self.steps
            if step.kind == "episodes"
        )
        began = sum(
            step.kind == "training" and step.state not in ("asked", "declined")
            for step in self.steps
        )
        return {
            "episodes": max(0, self.limits.episodes - made),
            "trainings": max(0, self.limits.trainings - began),
            "usd": max(0.0, self.limits.usd - self.paid - sum(self.held.values())),
        }


def _was_tried(last: Step) -> bool:
    """Whether anybody may have seen a part of this last exam: then there is no other one."""
    if last.state == "failed":
        return (last.result or {}).get("tried") != 0
    return last.state != "declined"


class Experiments:
    def __init__(self, folder: Path, clock: Callable[[], float] = time.time) -> None:
        self.folder, self._clock = folder, clock
        self._changing = threading.Lock()

    # ------------------------------------------------------------------ to read

    def get(self, name: str) -> Experiment:
        """KeyError: there is none. ValueError: its file is damaged."""
        try:
            data = json.loads(self._file(name).read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise KeyError(name) from None
        one = Experiment.model_validate(data)
        if one.id != name:
            raise ValueError("the record of another experiment")
        return one

    def all(self) -> tuple[list[Experiment], list[str]]:
        """Newest first, and the ids of those that cannot be read."""
        rows, broken = [], []
        for file in self.folder.glob("*.json"):
            if not re.fullmatch(evaluation.ID, file.stem):
                continue
            try:
                rows.append(self.get(file.stem))
            except KeyError:
                pass
            except (OSError, ValueError, RecursionError) as exc:
                log.warning("experiment %s cannot be read: %s", file.stem, type(exc).__name__)
                broken.append(file.stem)
        return sorted(rows, key=lambda row: row.created_at, reverse=True), sorted(broken)

    def current(self) -> Experiment | None:
        return next((row for row in self.all()[0] if row.end is None), None)

    # ------------------------------------------------------------------ for a person

    def start(self, name: str) -> Experiment:
        with self._change(name) as one:
            if one.end is not None:
                raise NotNow(OVER)
            if one.started_at is not None:
                raise NotNow("This experiment began already.")
            one.started_at = self._clock()
            one.events = ["started"]
        return one

    def go_on(self, name: str) -> Experiment:
        with self._change(name) as one:
            if one.state != "paused":
                raise NotNow("This experiment is not paused.")
            one.paused, one.looked = None, len(one.steps)
            one.events.append("went on")
            one.wakes, one.wake_at, one.reminded = 0, None, False
        return one

    def stop(self, name: str) -> Experiment:
        """For good; also a plan that is not wanted. What runs already is not touched here."""
        return self._over(name, "stopped")

    def put_aside(self, name: str) -> None:
        """A record that cannot be read, so that a new experiment can begin. The file stays."""
        with self._alone():
            try:
                self.get(name)
            except (ValueError, RecursionError):
                file = self._file(name)
                file.replace(
                    file.with_suffix(f".{int(self._clock())}-{secrets.token_hex(3)}.damaged")
                )
                return
        raise NotNow("This record can be read. End the experiment instead.")

    # ------------------------------------------------------------------ for the code around it

    def plan(
        self, *, goal: str, scene: Scene, measure: Measure, limits: Limits, by: str
    ) -> Experiment:
        with self._alone():
            rows, broken = self.all()
            if broken:  # nobody can tell whether it goes on
                raise NotNow(DAMAGED)
            waiting = [row for row in rows if row.end is None]
            if any(row.started_at is not None for row in waiting):
                raise NotNow(ONE)
            made = Experiment(
                v=1,
                id=uuid.uuid4().hex[:12],
                goal=goal,
                by=by,
                scene=scene,
                measure=measure,
                limits=limits,
                created_at=self._clock(),
            )
            for row in waiting:
                row.end, row.ended_at = "stopped", self._clock()
                self._write(row)
            self._write(made)
        return made

    def pause(self, name: str, why: Pause) -> Experiment:
        with self._change(name) as one:
            if one.started_at is None or one.end is not None:
                raise NotNow(NOT_STARTED if one.end is None else OVER)
            one.paused = one.paused or why
        return one

    def halt(self, why: Pause) -> None:
        """A person stopped everything while no app was at work."""
        one = self.current()
        if one is not None and one.started_at is not None:
            with contextlib.suppress(NotNow):  # it ended just now
                self.pause(one.id, why)

    def give_up(self, name: str) -> Experiment:
        """The app sees no way on."""
        return self._over(name, "not_reached")

    def begin(
        self,
        name: str,
        kind: Kind,
        *,
        now: Scene,
        episodes: int | None = None,
        why: str | None = None,
        card: str | None = None,
        chat: str | None = None,
        dataset: str | None = None,
    ) -> Step:
        """Before the work is given to anybody: what it may use is put aside here. ``now``: the
        scene as it is. With ``card`` it waits for a person, else it runs."""
        if kind == "episodes" and (type(episodes) is not int or not 1 <= episodes <= MOST_AT_ONCE):
            raise ValueError(f"1 to {MOST_AT_ONCE} episodes at a time")
        pause: tuple[Pause, str] | None = None
        with self._change(name) as one:
            self._may_go_on(one)
            if self._is_late(one):
                pause = "limit", LATE
            elif now != one.scene:
                pause = "scene", OTHER_SCENE
            if pause is not None:
                one.paused = pause[0]
            else:
                self._has_room(one, kind, episodes)
                step = Step(
                    n=max((row.n for row in one.steps), default=0) + 1,
                    kind=kind,
                    state="running" if card is None else "asked",
                    began_at=self._clock(),
                    episodes=episodes if kind == "episodes" else None,
                    card=card,
                    chat=chat,
                    dataset=dataset,
                    why=why,
                )
                one.steps.append(step)
                one.reminded = False
                one.events = [event for event in one.events if event != IDLE]
        if pause is not None:
            raise NotNow(pause[1])
        return step

    def began(self, name: str, n: int, **links: str) -> None:
        """A person agreed, or it is known now which job, dataset or training it is."""
        if not links.keys() <= {"job", "dataset", "training"}:
            raise ValueError("not a link of a step")
        with self._change(name) as one:
            step = self._step(one, n)
            if "job" in links and step.gave_up:  # it is there after all
                step.ended_at, step.result = None, None
            if step.ended_at is None:
                step.state = "running"
            for key, value in links.items():
                setattr(step, key, value)

    @contextmanager
    def paying(self) -> Iterator[bool]:
        """Held from before a card is read until it says what came of its training. False: another
        one is being paid for, maybe by another panel of this computer. It ends with its process."""
        with _file_lock(self.folder / ".paying", blocking=False) as free:
            yield free

    def pay(self, name: str, card: str) -> None:
        """Just before the training of this card is paid for. From here on it counts as begun,
        until ``unpaid``. NotNow: it must not begin. That nobody pays twice with one card is up
        to the card: a step that was put aside before the agent ended can be paid for after it."""
        late = False
        with self._change(name) as one:
            self._may_go_on(one)
            step = next((s for s in one.steps if s.card == card), None)
            if step is None or step.kind != "training" or not step.unpaid:
                raise NotNow(NO_STEP)
            if late := self._is_late(one):
                one.paused = "limit"
            else:
                step.state = "running"
        if late:
            raise NotNow(LATE)

    def unpaid(self, name: str, card: str) -> None:
        """Only for who called ``pay``, and knows that nothing began."""
        with self._change(name) as one:
            for step in one.steps:
                if step.card == card and step.state == "running" and step.training is None:
                    step.state = "asked"

    def drop(self, name: str, n: int) -> None:
        """Its work could not even be asked for: as if it had not been tried."""
        with self._change(name) as one:
            one.steps.remove(self._step(one, n))

    def finish(
        self,
        name: str,
        n: int,
        how: Over,
        *,
        made: int | None = None,
        result: dict[str, Any] | None = None,
        only: Literal["asked"] | None = None,
    ) -> bool:
        """False: that was known already, or it is not ``only`` asked for any more. An exam
        says ``result["scores"]``."""
        with self._change(name) as one:
            step = self._step(one, n)
            if step.ended_at is not None or only not in (None, step.state):
                return False
            step.state, step.ended_at = how, self._clock()
            step.made, step.result = made, result
            if one.end is None and how == "done":
                self._decide(one, step)
            if one.end != "stopped":
                one.events.append(f"step {n} {step.state}")
                if one.end is not None:
                    one.events.append("ended")
            last = one.steps[max(one.looked, len(one.steps) - ERRORS) :]
            if len(last) == ERRORS and all(row.state == "failed" for row in last):
                if one.end is None:
                    one.paused = one.paused or "errors"
        return True

    def to_wake(self) -> str | None:
        """An experiment with something to tell. ``waking`` decides whether it is time."""
        rows, now = self.all()[0], self._clock()
        ready = (row for row in rows if row.events and row.state not in ("planned", "paused"))
        return next((row.id for row in ready if now >= (row.wake_at or 0)), None)

    def waking(self, name: str) -> list[str]:
        """What to tell the app now; nothing: let it sleep. When ``woke`` does not follow, the same
        is told again later: also after an agent that ended in between."""
        with self._change(name) as one:
            sleeps = one.state in ("planned", "paused") or (one.end and "ended" not in one.events)
            if sleeps or not one.events or self._clock() < (one.wake_at or 0):
                return []
            if one.end is None and self._is_late(one):
                one.paused = "limit"
                return []
            if one.wakes > len(AGAIN_S):  # none of them came to an end, nor did the agent
                if one.end is None:
                    one.paused = "provider"
                else:
                    one.events = []
                return []
            one.wake_at = self._clock() + AGAIN_S[min(one.wakes, len(AGAIN_S) - 1)]
            one.wakes += 1
            return list(one.events)

    def woke(self, name: str, told: list[str], how: How) -> None:
        """How the turn of the app ended that was told this."""
        with self._change(name) as one:
            if how in ("done", "limit"):
                for event in told:  # and never what happened meanwhile
                    if event in one.events:
                        one.events.remove(event)
                one.wakes, one.wake_at = 0, None
                if one.state == "working" and not one.events:
                    if one.reminded:
                        one.paused = "idle"
                    else:
                        one.events, one.reminded = [IDLE], True
            elif one.end is not None:
                one.events = []  # it only wanted to write about the end
            elif how == "cancelled":
                one.paused = one.paused or "stopped"
            elif how in ("key", "refused") or one.wakes > len(AGAIN_S):
                one.paused = one.paused or "provider"

    def say(self, name: str, text: str, by: str) -> Experiment:
        with self._change(name) as one:
            note = Note(at=self._clock(), by=by, text=text)
            one.notes = [*one.notes, note][-MOST_NOTES:]
        return one

    def allow(self, name: str, request: str, usd: float) -> bool:
        """Put the most that a request to the model can cost aside. False: it would be too much."""
        if not is_sum(usd):
            raise ValueError("not a sum")
        with self._change(name) as one:
            if one.end in (None, "stopped"):  # after its last exam it may still write about it
                self._may_go_on(one)
            enough = usd <= one.left()["usd"] and (one.end is not None or not self._is_late(one))
            if enough:
                one.held[request] = usd
            elif one.end is None:
                one.paused = "limit"
        return enough

    def settle(self, name: str, request: str, usd: float) -> None:
        """What it did cost. Without an answer nobody calls this, and the most stays."""
        if not is_sum(usd):
            raise ValueError("not a sum")
        with self._change(name) as one:
            if one.held.pop(request, None) is not None:
                one.paid += usd

    # ------------------------------------------------------------------ inside

    @staticmethod
    def _may_go_on(one: Experiment) -> None:
        if one.end is not None:
            raise NotNow(OVER)
        if one.started_at is None:
            raise NotNow(NOT_STARTED)
        if one.paused is not None:
            raise NotNow(PAUSED)

    def _is_late(self, one: Experiment) -> bool:
        assert one.started_at is not None
        return self._clock() - one.started_at > one.limits.days * DAY_S

    @staticmethod
    def _has_room(one: Experiment, kind: Kind, episodes: int | None) -> None:
        if any(row.kind == "final_exam" and _was_tried(row) for row in one.steps):
            raise NotNow(LAST)
        open_ = next((row.n for row in one.steps if row.ended_at is None), None)
        if kind == "final_exam" and open_ is not None:
            raise NotNow(f"The last exam comes after all else: wait for step {open_} first.")
        if kind == "final_exam" and one.best is None:
            raise NotNow(NO_MODEL)
        left = one.left()
        if kind == "episodes" and (episodes or 0) > left["episodes"]:
            more = f"{left['episodes']} more episodes" if left["episodes"] else "no more episodes"
            raise NotNow(f"This experiment may make {more}.")
        if kind == "training":
            if any(row.kind == "training" and row.state == "asked" for row in one.steps):
                raise NotNow(CARD)
            if not left["trainings"]:
                raise NotNow("This experiment may begin no more trainings.")

    @staticmethod
    def _decide(one: Experiment, step: Step) -> None:
        """Never by the words of an app."""
        if step.kind not in ("exam", "final_exam"):
            return
        try:
            scores = _SCORES.validate_python((step.result or {})["scores"])
        except (KeyError, ValueError):
            step.state = "failed"
            return
        round_ = (step.result or {}).get("round")
        if step.kind == "final_exam":
            worked, total = scores.get(one.best.model, (0, 0)) if one.best else (0, 0)
            if total < FINAL_PLACES:
                step.state = "failed"
                return
            reached = worked * one.measure.places >= one.measure.wanted * total
            one.end, one.ended_at = ("reached" if reached else "not_reached"), step.ended_at
            return
        if any(total < one.measure.places for _, total in scores.values()):
            return
        if any(row.kind == "final_exam" and _was_tried(row) for row in one.steps):
            return  # it came late: the last exam is about the best one of before
        if one.best is not None:
            if one.best.model not in scores:
                return
            one.best.worked, one.best.total = scores[one.best.model]
            one.best.round = round_
        for model, (worked, total) in scores.items():
            if one.best is None or worked * one.best.total > one.best.worked * total:
                one.best = Best(model=model, worked=worked, total=total, round=round_)

    def _over(self, name: str, end: End) -> Experiment:
        with self._change(name) as one:
            if one.end is not None:
                raise NotNow(OVER)
            if one.started_at is None and end != "stopped":
                raise NotNow(NOT_STARTED)
            one.end, one.ended_at, one.events = end, self._clock(), []
        return one

    @staticmethod
    def _step(one: Experiment, n: int) -> Step:
        for step in one.steps:
            if step.n == n:
                return step
        raise KeyError(n)

    def _file(self, name: str) -> Path:
        if not re.fullmatch(evaluation.ID, name):
            raise KeyError(name)
        return self.folder / f"{name}.json"

    @contextmanager
    def _alone(self) -> Iterator[None]:
        with self._changing, _file_lock(self.folder / ".lock"):
            yield

    @contextmanager
    def _change(self, name: str) -> Iterator[Experiment]:
        """Written only when nothing was raised, and only when something changed."""
        with self._alone():
            one = self.get(name)
            before = one.model_dump(mode="json", warnings=False)
            yield one
            if one.model_dump(mode="json", warnings=False) != before:
                self._write(one)

    def _write(self, one: Experiment) -> None:
        data = one.model_dump(mode="json", exclude_none=True, warnings=False)
        Experiment.model_validate(data)  # never a file that cannot be read back
        text = json.dumps(data, indent=1, ensure_ascii=False)
        oscompat.atomic_write_text(self._file(one.id), text)


def scene_of(params: dict[str, Any]) -> Scene:
    """The table that a job of the simulation is given."""
    from armlab.sim import scenebuild, scenefile

    file = None if params["file"] is None else scenefile.validate(params["file"])
    return Scene(
        name=params["scene"],
        scene_id=scenebuild.setup(params["scene"], file).scene_id(),
        gripper_turn=params["gripper_turn"],
    )


class Doing:
    """The step of a tool that begins a job."""

    def __init__(self, lab: Experiments, one: Experiment, kind: Kind, fields: dict[str, Any]):
        self.one, self.n = one, None
        self._lab, self._kind, self._fields = lab, kind, fields

    def look(self, params: dict[str, Any]) -> None:
        """Just before the job is queued. It says whose it is, so that it is found again when the
        agent ends before ``began``."""
        self.begin(scene_of(params), params)

    def begin(self, now: Scene, params: dict[str, Any]) -> None:
        self.n = self._lab.begin(self.one.id, self._kind, now=now, **self._fields).n
        params["experiment"] = [self.one.id, self.n]

    def began(self, job: str) -> dict[str, Any]:
        """What the tool tells about the experiment."""
        assert self.n is not None
        try:
            self._lab.began(self.one.id, self.n, job=job)
            return {"experiment": self.one.id, "left": self._lab.get(self.one.id).left()}
        except OSError as exc:  # the job says whose it is
            log.warning("the job of an experiment was not noted: %s", exc)
            return {"experiment": self.one.id}


@contextmanager
def doing(lab: Experiments | None, name: str, kind: Kind, **fields: Any) -> Iterator[Doing]:
    """ToolError: why not. What was put aside for it is given back then."""
    try:
        if lab is None:
            raise KeyError(name)
        step = Doing(lab, lab.get(name), kind, fields)
    except KeyError:
        raise ToolError(NONE) from None
    except ValueError:
        raise ToolError("The record of this experiment is damaged. A person has to look.") from None
    try:
        yield step
    except Unsure:
        raise  # it may have begun: the watch finds out
    except BaseException as exc:
        if step.n is not None:
            lab.drop(name, step.n)
        if isinstance(exc, NotNow):
            raise ToolError(str(exc)) from None
        raise
