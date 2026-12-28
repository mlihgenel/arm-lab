"""Evaluation rounds: the same tries for one to four models, and what the results say.

``<state>/evaluations/<id>.json`` holds a whole round: the plan, which is fixed when the round is
made, and one row for every run. A run that does not count (the person repeats it, or the process of
the model broke) stays as a row whose ``worked`` is null. The file can be read on another computer.
"""

from __future__ import annotations

import json
import logging
import math
import random
import re
import statistics
import uuid
from collections import Counter
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from armlab import oscompat, paths
from armlab.jobs import ACTIVE, Store, _file_lock, now, runner_alive
from armlab.policy import POLICY_LOOK_S, POLICY_SECONDS
from armlab.sim.scene import EXAM_FROM, MAX_SEED, any_seed

log = logging.getLogger(__name__)

SCHEMA = 1
FEW = 20  # with fewer tries of a model the panel makes no firm statement
WHY = ("reach", "grip", "drop", "miss", "help", "other")
Why = Literal["reach", "grip", "drop", "miss", "help", "other"]
By = Literal["person", "exam"]
ID = r"^[0-9a-f]{12}$"
ModelId = Annotated[str, Field(pattern=ID)]
Place = Annotated[int, Field(ge=1, le=999)]
FINAL_EXAM_OFFSET = 1_000_000
FINAL_EXAM_FROM = EXAM_FROM + FINAL_EXAM_OFFSET
QUARTERS = ("back left", "back right", "front left", "front right")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Scene(_Strict):
    """The simulated scene of a round: results from another one cannot be compared."""

    name: str
    scene_id: str
    gripper_turn: int


class RoundSpec(_Strict):
    title: str = Field(max_length=80)
    target: Literal["real", "sim", "mock"]
    by: By = "person"
    seconds: float = Field(ge=POLICY_SECONDS[0], le=POLICY_SECONDS[1])
    look_every_s: float = Field(ge=POLICY_LOOK_S[0], le=POLICY_LOOK_S[1])
    blind: bool = False  # the panel shows "Model 1" until the round is over
    scene: Scene | None = None
    models: list[ModelId] = Field(min_length=1, max_length=4)
    names: dict[str, str]  # for a computer that does not have these models
    places: list[Place] = Field(min_length=1, max_length=100)

    @field_validator("title")
    @classmethod
    def _titled(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("a round needs a name")
        return value.strip()

    @model_validator(mode="after")
    def _makes_sense(self) -> RoundSpec:
        for name, values in (("models", self.models), ("places", self.places)):
            if len(set(values)) != len(values):
                raise ValueError(f"{name} must be different from each other")
        if (self.target == "sim") != (self.scene is not None):
            raise ValueError("a simulated round, and only that, belongs to a scene")
        if self.by == "exam" and self.target != "sim":
            raise ValueError("an automatic exam only runs in simulation")
        if self.by == "exam" and self.blind:
            raise ValueError("only a person's round can be blind")
        if set(self.names) != set(self.models):
            raise ValueError("every model needs a name")
        return self


class PlanItem(_Strict):
    n: int
    model: str
    place: int
    seed: int | None = None  # where the simulated object is put


class TryResult(_Strict):
    attempt: str = Field(pattern=ID)  # the run of the worker
    worked: bool | None  # None: it does not count, and the same try comes again
    why: Why | None = None
    note: str | None = Field(default=None, max_length=500)
    seconds: float | None = None
    end: Literal["time", "stop", "estop", "problem"] | None = None
    seed: int | None = None  # where the simulated object really was
    start_at: tuple[float, float] | None = None  # metres on the table
    auto: bool = False  # the simulation said whether it worked
    seen_at_start: bool | None = None  # the object in the first picture; None: nobody looked

    @field_validator("note")
    @classmethod
    def _noted(cls, value: str | None) -> str | None:
        return (value or "").strip() or None

    @model_validator(mode="after")
    def _why_not(self) -> TryResult:
        if self.why is not None and self.worked is not False:
            raise ValueError("only a try that did not work has a reason")
        return self


class Try(TryResult):
    n: int
    at: str


class Round(RoundSpec):
    v: Literal[1] = SCHEMA
    id: str = Field(pattern=ID)
    created_at: str
    closed_at: str | None = None
    answer_ms: float | None = Field(default=None, ge=0)
    job: str | None = None
    final: bool = False
    max_speed: float | None = Field(default=None, gt=0)
    joint_margin_deg: float | None = Field(default=None, ge=0)
    start_area: tuple[tuple[float, float], tuple[float, float]] | None = None
    training_exam_seeds: dict[str, int | None] | None = None
    plan: list[PlanItem]
    tries: list[Try] = Field(default_factory=list)


# ------------------------------------------------------------------ numbers


def wilson(worked: int, total: int) -> tuple[float, float]:
    """The 95% range of a success rate."""
    if total == 0:
        return 0.0, 1.0
    z = 1.959963984540054
    share, scale = worked / total, 1 + z * z / total
    middle = (share + z * z / (2 * total)) / scale
    half = z * math.sqrt(share * (1 - share) / total + z * z / (4 * total * total)) / scale
    low = 0.0 if worked == 0 else max(0.0, middle - half)
    return low, 1.0 if worked == total else min(1.0, middle + half)


def mcnemar(better: int, worse: int) -> float:
    """How often equal models would differ at least this unevenly (exact, two-sided)."""
    n = better + worse
    tail = sum(math.comb(n, k) for k in range(min(better, worse) + 1)) / 2**n
    return min(1.0, 2 * tail)


# ------------------------------------------------------------------ the plan


def plan(
    models: list[str], places: list[int], seeds: list[int] | None, rng_seed: int
) -> list[PlanItem]:
    """Every model at every place, in a mixed order. All models see a place before the next place
    comes: a round that ends early is still fair, and an object stays where it is for longer."""
    rng = random.Random(rng_seed)
    spots = list(zip(places, seeds or [None] * len(places), strict=True))
    rng.shuffle(spots)
    items: list[PlanItem] = []
    for place, seed in spots:
        for model in rng.sample(models, len(models)):
            items.append(PlanItem(n=len(items), model=model, place=place, seed=seed))
    return items


def exam_seeds(count: int, final: bool, used: set[int]) -> list[int]:
    """Seeds for an automatic exam: fixed sequence for development, fresh random ones for final."""
    if count < 0:
        raise ValueError("count must not be negative")
    if not final:
        if count > FINAL_EXAM_OFFSET:
            raise ValueError("too many development exam seeds")
        return [EXAM_FROM + i for i in range(count)]
    available = MAX_SEED - FINAL_EXAM_FROM + 1
    blocked = sum(1 for seed in used if FINAL_EXAM_FROM <= seed <= MAX_SEED)
    if count > available - blocked:
        raise ValueError("not enough unused final exam seeds left")
    rng = random.SystemRandom()
    chosen: list[int] = []
    seen = set(used)
    while len(chosen) < count:
        seed = rng.randint(FINAL_EXAM_FROM, MAX_SEED)
        if seed not in seen:
            seen.add(seed)
            chosen.append(seed)
    return chosen


def create(spec: RoundSpec, seeds: list[int] | None = None, **exam: Any) -> Round:
    chance = random.SystemRandom()
    models = list(spec.models)
    if spec.blind:  # else "Model 1" would be the one that was chosen first
        chance.shuffle(models)
    if spec.by != "exam" and exam:
        raise ValueError("only an exam round takes exam details")
    if spec.by == "exam" and seeds is None:
        raise ValueError("an exam round needs its seeds")
    if seeds is not None:
        if spec.target != "sim":
            raise ValueError("only a simulated round has seeds")
        if len(seeds) != len(spec.places):
            raise ValueError("one seed per place is needed")
        chosen: list[int] | None = list(seeds)
    elif spec.target == "sim":
        chosen = [any_seed(chance) for _ in spec.places]
    else:
        chosen = None
    round_ = Round(
        **{**spec.model_dump(), "models": models, **exam},
        id=uuid.uuid4().hex[:12],
        created_at=now(),
        plan=plan(models, spec.places, chosen, chance.getrandbits(32)),
    )
    with _lock():
        _write(round_)
    return round_


# ------------------------------------------------------------------ the files


def _folder() -> Path:
    return paths.state_dir() / "evaluations"


def round_file(round_id: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{12}", round_id):
        raise KeyError(round_id)
    return _folder() / f"{round_id}.json"


def _lock():
    return _file_lock(_folder() / ".lock")


def _write(round_: Round) -> None:
    oscompat.atomic_write_text(round_file(round_.id), round_.model_dump_json(indent=2))


def _read_raw(round_id: str) -> Round:
    """KeyError: there is no such round. ValueError: its file is damaged or newer."""
    path = round_file(round_id)
    try:
        found = Round.model_validate(json.loads(path.read_text(encoding="utf-8")))
        if found.id != round_id or [i.n for i in found.plan] != list(range(len(found.plan))):
            raise ValueError("not the round of this name")
        if any(not 0 <= t.n < len(found.plan) for t in found.tries):
            raise ValueError("a result of no try")
    except FileNotFoundError:
        raise KeyError(round_id) from None
    except (OSError, ValueError, RecursionError) as exc:
        log.warning("evaluation round %s: %s", path.name, exc)
        raise ValueError(f"The round cannot be read: {path}") from None
    return found


def _job_is_active(
    job_id: str,
    store: Store,
    scanned: tuple[dict[str, dict[str, Any]], set[str]] | None = None,
) -> bool:
    """Whether an exam job may still be running. Unreadable records count as active; pruned ones
    do not."""
    if scanned is not None:
        records_by_id, unreadable = scanned
        if job_id in unreadable:
            return True
        record = records_by_id.get(job_id)
        if record is None:
            return False
    else:
        try:
            job_file = store._file(job_id, ".json")
        except KeyError:
            return False
        if not job_file.exists():
            return False
        try:
            record = store.get(job_id)
        except KeyError:
            return True  # the file is on disk, just unreadable right now
    if record["state"] not in ACTIVE:
        return False
    if record["state"] == "queued" or record.get("pid") is None:
        return True
    return runner_alive(record)


def _close_orphan(round_: Round) -> Round:
    with _lock():
        current = _read_raw(round_.id)
        if current.closed_at is None:
            current.closed_at = now()
            _write(current)
        return current


def read(round_id: str) -> Round:
    """KeyError: there is no such round. ValueError: its file is damaged or newer."""
    # Read the round FIRST, then check its job: the reverse could close a brand-new exam.
    found = _read_raw(round_id)
    if found.by == "exam" and found.closed_at is None and found.job is not None:
        if not _job_is_active(found.job, Store()):
            found = _close_orphan(found)
    return found


def rounds() -> tuple[list[Round], list[str]]:
    """The rounds, newest first, and the names of the files that cannot be read."""
    found, broken = [], []
    for path in sorted(_folder().glob("*.json")):
        try:
            found.append(_read_raw(path.stem))
        except (KeyError, ValueError):
            broken.append(path.name)
    # Read all rounds FIRST, then scan jobs, so a newly started exam is never mistaken for gone.
    if any(r.by == "exam" and r.closed_at is None and r.job is not None for r in found):
        store = Store()
        records, unreadable = store.scan()
        scanned = ({r["id"]: r for r in records}, set(unreadable))
        found = [
            _close_orphan(r)
            if (
                r.by == "exam"
                and r.closed_at is None
                and r.job is not None
                and not _job_is_active(r.job, store, scanned)
            )
            else r
            for r in found
        ]
    return sorted(found, key=lambda r: r.created_at, reverse=True), broken


# ------------------------------------------------------------------ the results


def counted(round_: Round) -> dict[int, Try]:
    return {t.n: t for t in round_.tries if t.worked is not None}


def _secret(round_: Round) -> bool:
    return round_.blind and not round_.closed_at


def hidden() -> set[str]:
    """The runs of the blind rounds that go on: beside a model they would tell which one it is."""
    return {t.attempt for round_ in rounds()[0] if _secret(round_) for t in round_.tries}


def results(round_: Round) -> dict[str, dict[str, int]] | None:
    """How often each model worked; None while a blind round goes on: it would name them."""
    if _secret(round_):
        return None
    known = counted(round_)
    found = {model: {"worked": 0, "total": 0} for model in round_.models}
    for item in round_.plan:
        if item.n in known:
            found[item.model]["total"] += 1
            found[item.model]["worked"] += bool(known[item.n].worked)
    return found


def next_item(round_: Round) -> PlanItem | None:
    if round_.closed_at:
        return None
    known = counted(round_)
    return next((item for item in round_.plan if item.n not in known), None)


def _check_writer(round_: Round, by: str) -> None:
    if by not in ("person", "exam"):
        raise ValueError("by must be 'person' or 'exam'")
    if round_.by != by:
        if round_.by == "exam":
            raise ValueError("This round is tested by itself and cannot be changed.")
        raise ValueError("Only a person can write into this round.")


def note(round_id: str, n: int, result: TryResult, by: str = "person") -> Round:
    """Keep the result of a try. A second answer for the same run corrects the first."""
    with _lock():
        round_ = _read_raw(round_id)
        _check_writer(round_, by)
        if not 0 <= n < len(round_.plan):
            raise ValueError("The round has no such try.")
        before = next((t for t in round_.tries if t.attempt == result.attempt), None)
        if before is not None and before.n != n:
            raise ValueError("This run belongs to another try of the round.")
        if round_.closed_at and (before is None or result.worked is None):
            raise ValueError("The round is over.")
        if result.worked is not None:
            if result.end == "problem":
                raise ValueError("The process of the model broke, so this try does not count.")
            if (known := counted(round_).get(n)) and known.attempt != result.attempt:
                raise ValueError("This try already has a result.")
        row = Try(**result.model_dump(), n=n, at=now())
        round_.tries = [t for t in round_.tries if t.attempt != result.attempt] + [row]
        if not round_.closed_at and next_item(round_) is None:
            round_.closed_at = now()
        _write(round_)
        return round_


def close(round_id: str, by: str = "person") -> Round:
    """No more tries. The results stay."""
    with _lock():
        round_ = _read_raw(round_id)
        _check_writer(round_, by)
        if not round_.closed_at:
            round_.closed_at = now()
            _write(round_)
        return round_


# ------------------------------------------------------------------ the report


def _compare(round_: Round, known: dict[int, Try]) -> dict[str, Any]:
    """The second model against the first, at the places that both have seen."""
    first, second = round_.models
    pairs: dict[int, dict[str, Try]] = {}
    for item in round_.plan:
        if item.n in known:
            pairs.setdefault(item.place, {})[item.model] = known[item.n]
    better, worse, same, other = [], [], 0, 0
    for place, pair in sorted(pairs.items()):
        if len(pair) < 2:
            continue
        if pair[first].seed != pair[second].seed:
            other += 1
        elif pair[first].worked == pair[second].worked:
            same += 1
        else:
            (better if pair[second].worked else worse).append(place)
    return {
        "better": better,
        "worse": worse,
        "same": same,
        "other_place": other,
        "p": mcnemar(len(better), len(worse)),
    }


def scene_start_area(
    scene_name: str, file: Any | None
) -> tuple[tuple[float, float], tuple[float, float]] | None:
    """Target start area ``((x_min, x_max), (y_min, y_max))`` from a job's scene snapshot."""
    from armlab.sim.scene import _SCENE_SPECS

    if file is None:
        spec = _SCENE_SPECS.get(scene_name)
        return None if spec is None else (spec.reach_x, spec.reach_y)
    target = next((obj for obj in file.objects if obj.id == file.task.put), None)
    if target is None:
        return None

    def span(value: float | tuple[float, float]) -> tuple[float, float]:
        return value if isinstance(value, tuple) else (value, value)

    return span(target.start.x), span(target.start.y)


def by_area(
    round_: Round,
    x: tuple[float, float],
    y: tuple[float, float],
    *,
    model: str | None = None,
) -> dict[str, dict[str, int]]:
    """Counted tries split across the start area (four quarters, or two halves if one axis is
    fixed). Pass ``model`` to count only that model's tries.

    Coordinates follow the scene frame (arm at x=0, y=0; +x away from the arm, +y to its left):
    ``x >= mid_x`` is ``back`` (else ``front``), and ``y >= mid_y`` is ``left`` (else ``right``).
    Tries without ``start_at`` are skipped. A fixed start place returns an empty dict.
    """
    if x[0] > x[1] or y[0] > y[1]:
        raise ValueError("start area bounds must be ordered")
    x_fixed, y_fixed = x[0] == x[1], y[0] == y[1]
    if x_fixed and y_fixed:
        return {}
    mid_x, mid_y = (x[0] + x[1]) / 2, (y[0] + y[1]) / 2
    if x_fixed:
        keys: tuple[str, ...] = ("left", "right")
    elif y_fixed:
        keys = ("back", "front")
    else:
        keys = QUARTERS
    found = {name: {"worked": 0, "total": 0} for name in keys}
    known = counted(round_)
    for item in round_.plan:
        if model is not None and item.model != model:
            continue
        row = known.get(item.n)
        if row is None or row.start_at is None:
            continue
        px, py = row.start_at
        if x_fixed:
            area = "left" if py >= mid_y else "right"
        elif y_fixed:
            area = "back" if px >= mid_x else "front"
        else:
            area = f"{'back' if px >= mid_x else 'front'} {'left' if py >= mid_y else 'right'}"
        found[area]["total"] += 1
        found[area]["worked"] += bool(row.worked)
    return found


def report(round_: Round) -> dict[str, Any]:
    known = counted(round_)
    rows = []
    for model in round_.models:
        mine = [known[i.n] for i in round_.plan if i.model == model and i.n in known]
        worked = sum(1 for t in mine if t.worked)
        low, high = wilson(worked, len(mine))
        times = [t.seconds for t in mine if t.seconds is not None]
        unseen = [t for t in mine if t.seen_at_start is False]
        looked = any(t.seen_at_start is not None for t in mine)
        rows.append(
            {
                "model": model,
                "worked": worked,
                "total": len(mine),
                "low": low,
                "high": high,
                "median_s": statistics.median(times) if times else None,
                "why": dict(Counter(t.why for t in mine if t.why)),
                "unseen": {"worked": sum(bool(t.worked) for t in unseen), "total": len(unseen)}
                if looked
                else None,
            }
        )
    return {
        "models": rows,
        "compare": _compare(round_, known) if len(round_.models) == 2 else None,
        "few": any(row["total"] < FEW for row in rows),
        "left": len(round_.plan) - len(known),
    }
