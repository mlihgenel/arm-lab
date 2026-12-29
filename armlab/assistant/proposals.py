"""What AI apps suggest to a person. Nothing here is carried out: a person opens it in the panel,
where the same form, price and approval as always wait."""

from __future__ import annotations

import contextlib
import json
import logging
import re
import secrets
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any, Literal
from urllib.parse import quote

from pydantic import BaseModel, ConfigDict, Field, model_validator

from armlab import evaluation, modelload, oscompat, training
from armlab.assistant import advice
from armlab.assistant.data import NO_DATASET, NO_TRAINING, SAME_NAME, UNREADABLE, listed
from armlab.assistant.experiments import OVER, Experiments, Scene, doing
from armlab.assistant.registry import Answer, Card, Tool, ToolError, caller
from armlab.jobs import _file_lock, mask_paths
from armlab.policymodels import known_turn, recorded_sims
from armlab.recording import read_sidecar

if TYPE_CHECKING:
    from armlab.agent.runtime import AgentRuntime

log = logging.getLogger(__name__)

MOST = 20
REASON = 300
MOST_EPISODES = 50
MOST_LABELS = 1000
FULL = f"{MOST} suggestions wait for a person already. Ask them to look at those first."
CHANGED = "No longer valid: what it is about was changed or deleted."
NOT_NOW = "Not known now: the setup is open or the arm is being changed."
NEXT = "Nothing has begun. A person finds it on Home and under Training, and decides."
LABELS_NEXT = (
    "A person finds the suggestions on Home, under Training and on the episodes themselves, "
    "and decides."
)
OTHER_TABLE = (
    "These episodes are of another scene than this experiment, or the scene was changed since. "
    "Its tests would not be about what a model of them learned."
)
OTHER_TURN = (
    "The gripper was turned otherwise in these episodes than in this experiment. A model of them "
    "would see everything turned."
)
ONLY_PANEL = "Only the assistant of the panel can ask for a training of an experiment."
NO_MODEL = "This training left no model to go on from."

Text = Annotated[str, Field(min_length=1, max_length=200)]
Whole = Annotated[int, Field(ge=1)]


class Label(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    episode: Whole = Field(description="Counted from 1.")
    verdict: Literal["completed", "failed", "cut_short", "unsure"]
    why: Literal[*evaluation.WHY] | None = Field(None, description="Only for failed, if known.")
    seen: Text = Field(description="What in the pictures supports the verdict, in one sentence.")

    @model_validator(mode="after")
    def reason_only_for_failure(self) -> Label:
        if self.why is not None and self.verdict != "failed":
            raise ValueError("leave why out unless the verdict is failed")
        return self


class Proposal(BaseModel):
    """As it is in the file."""

    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    id: str = Field(pattern=r"^[0-9a-f]{12}$")
    kind: Literal["training", "episode_review", "episode_labels"]
    by: str
    created_at: float
    reason: str
    dataset: str | None = None
    dataset_id: str | None = None
    size: tuple[int | None, int | None] | None = None  # its episodes and frames then
    steps: int | None = None
    batch_size: int | None = None
    continue_from: str | None = None
    episodes: list[int] | None = None  # counted from 1
    labels: list[Label] | None = Field(None, min_length=1, max_length=MOST_LABELS)


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(
        max_length=REASON,
        description="Why, for the person: one or two plain sentences with the numbers it rests on.",
    )


class SuggestTraining(_Args):
    dataset: Text | None = Field(default=None, description="The name from dataset_list.")
    continue_from: Text | None = Field(
        default=None,
        description="The id of a training that left a model. Alone: train it for longer with its "
        "own data. With a dataset: train its model on that data.",
    )
    steps: int = Field(ge=1, le=500_000, description="In all, also when it goes on.")
    batch_size: int | None = Field(default=None, ge=1, le=256)
    experiment: str | None = Field(None, description="Its id, for a step of an experiment.")


class SuggestEpisodes(_Args):
    dataset: Text = Field(description="The name from dataset_list.")
    episodes: list[Whole] = Field(
        min_length=1, max_length=MOST_EPISODES, description="Counted from 1."
    )


class SuggestLabels(_Args):
    dataset: Text = Field(description="The name from dataset_list.")
    labels: list[Label] = Field(min_length=1, max_length=MOST_EPISODES)


def plain(text: str, empty: str = "Say why, in one or two sentences.") -> str:
    """One line, without secrets and without signs that could turn or hide what stands there."""
    line = " ".join(text.split())
    line = " ".join("".join(c for c in line if c.isprintable()).split())
    if not line:
        raise ToolError(empty)
    return mask_paths(line)


def _size(row: dict[str, Any]) -> tuple[int | None, int | None]:
    return row.get("episodes"), row.get("frames")


def _model_run(run_id: str) -> dict[str, Any] | None:
    if not re.fullmatch(r"[0-9a-f]{12}", run_id):
        return None
    try:
        return training.RunStore().get(run_id)
    except KeyError:
        return None


def named_model(run_id: str | None) -> str:
    """As a person knows it: an id tells them nothing."""
    run = _model_run(run_id or "")
    if run is None:
        return "a model"
    steps = f"{run['spec']['steps']:,} steps"
    if run["output_state"] != "verified" and run["checkpoint_step"]:  # it ended early
        steps = f"stopped at {run['checkpoint_step']:,} of {steps}"
    return f'the model of "{run["dataset"]}" ({steps})'


def _has_model(run: dict[str, Any]) -> bool:
    return run["output_state"] == "verified" or bool(run["checkpoint_step"])


def link(row: Proposal) -> str:
    def part(text: str | None) -> str:
        return quote(text or "", safe="")

    if row.kind == "episode_labels":
        assert row.labels
        first = next((label for label in row.labels if label.verdict != "completed"), row.labels[0])
        return f"/#/datasets/{part(row.dataset_id)}/episodes/{first.episode}"
    if row.kind == "episode_review":
        assert row.episodes
        return f"/#/datasets/{part(row.dataset_id)}/episodes/{row.episodes[0]}"  # from 1
    if row.continue_from is None:
        return f"/#/training/new/dataset/{part(row.dataset_id)}/{row.id}"
    how = "resume" if row.dataset is None else "finetune"
    return f"/#/training/new/{how}/{part(row.continue_from)}/{row.id}"


class Proposals:
    def __init__(self, file: Path, runtime: AgentRuntime) -> None:
        self.file, self.runtime = file, runtime
        self._changing = threading.Lock()

    # ------------------------------------------------------------------ for the panel

    def open(self) -> list[dict[str, Any]]:
        """Newest first. ``problem``: why a person cannot use it any more, or not now."""
        rows, _ = self._read()
        if not rows:
            return []
        try:
            datasets = self.datasets()
        except ToolError:
            datasets = None
        found = []
        for row in reversed(rows):
            shown = row.model_dump(exclude={"size"})
            found.append({**shown, "problem": self._problem(row, datasets)})
        return found

    def dismiss(self, proposal_id: str) -> bool:
        with self._changing, _file_lock(self.file.with_suffix(".lock")):
            rows, _ = self._read()
            left = [row for row in rows if row.id != proposal_id]
            if len(left) == len(rows):
                return False
            self._write(left)
        return True

    # ------------------------------------------------------------------ for the tools

    def datasets(self) -> list[dict[str, Any]]:
        return listed(self.runtime)

    def add(self, kind: str, reason: str, **fields: Any) -> Proposal:
        """The newer one of an app takes the place of its older one about the same thing."""
        row = Proposal(
            id=secrets.token_hex(6),
            kind=kind,
            by=caller.get(),
            created_at=time.time(),
            reason=plain(reason),
            **fields,
        )

        def about(one: Proposal) -> tuple:
            return one.kind, one.by, one.dataset_id, one.continue_from

        with self._changing, _file_lock(self.file.with_suffix(".lock")):
            rows, damaged = self._read()
            if row.kind == "episode_labels":
                assert row.labels
                merged = {
                    label.episode: label
                    for one in rows
                    if about(one) == about(row) and one.size == row.size
                    for label in one.labels or []
                }
                merged.update({label.episode: label for label in row.labels})
                if len(merged) > MOST_LABELS:
                    raise ToolError(
                        f"A suggestion can hold at most {MOST_LABELS} labels. "
                        "Ask the person to review it first."
                    )
                row.labels = [merged[index] for index in sorted(merged)]
            rows = [one for one in rows if about(one) != about(row)]
            if len(rows) >= MOST:
                raise ToolError(FULL)
            if damaged:
                oscompat.replace(self.file, self.file.with_suffix(".json.broken"))
            self._write([*rows, row])
        return row

    # ------------------------------------------------------------------ inside

    @staticmethod
    def _problem(row: Proposal, datasets: list[dict[str, Any]] | None) -> str | None:
        if row.continue_from is not None:
            run = _model_run(row.continue_from)
            if run is None or not _has_model(run):
                return CHANGED
        if row.dataset_id is None:
            return None
        if datasets is None:
            return NOT_NOW
        same = (d for d in datasets if d.get("dataset_id") == row.dataset_id)
        now = next((d for d in same if d["name"] == row.dataset), None)
        return None if now is not None and _size(now) == row.size else CHANGED

    def _read(self) -> tuple[list[Proposal], bool]:
        """Oldest first, and whether the file is damaged. An OSError goes to the caller."""
        try:
            text = self.file.read_bytes().decode("utf-8")
            rows = json.loads(text)["proposals"]
            return [Proposal.model_validate_json(json.dumps(row)) for row in rows], False
        except FileNotFoundError:
            return [], False
        except (ValueError, TypeError, KeyError, RecursionError):  # a ValidationError is the first
            log.warning("the file with the suggestions of AI apps is damaged: %s", self.file)
            return [], True

    def _write(self, rows: list[Proposal]) -> None:
        text = json.dumps({"proposals": [row.model_dump(mode="json") for row in rows]}, indent=1)
        oscompat.atomic_write_text(self.file, text)


def tools(box: Proposals, lab: Experiments | None = None) -> list[Tool]:
    def dataset(name: str) -> dict[str, Any]:
        found = [row for row in box.datasets() if row["name"] == name and not row.get("linked")]
        if not found:
            raise ToolError(NO_DATASET)
        if len(found) > 1:
            raise ToolError(SAME_NAME)
        return found[0]

    def of(row: dict[str, Any]) -> dict[str, Any]:
        return {"dataset": row["name"], "dataset_id": row["dataset_id"], "size": _size(row)}

    def told(row: Proposal, about: str, warnings: tuple[str, ...] = ()) -> Answer:
        more = {"warnings": [*warnings]} if warnings else {}
        return Answer({"suggested": True, "next": NEXT, **more}, link(row), note=about)

    def warned(fields: dict[str, Any]) -> tuple[str, ...]:
        """For a new model of simulated episodes: of others nobody measured how many it takes."""
        if fields.get("dataset_id") is None or fields.get("continue_from") is not None:
            return ()
        row = next((r for r in box.datasets() if r["dataset_id"] == fields["dataset_id"]), {})
        count = row.get("episodes")
        if row.get("source") != "sim" or type(count) is not int:
            return ()
        few = advice.few_episodes(box.runtime, count, advice.scene_of_dataset(row))
        return () if few is None else (few,)

    def fits(fields: dict[str, Any], scene: Scene) -> None:
        """What the model learns from is of the table that its tests are on, as far as anybody
        noted that. ToolError: it is not."""
        sims, turns = [], []
        with contextlib.suppress(OSError, ValueError, RuntimeError):
            if fields["dataset_id"] is not None:
                sims = recorded_sims(read_sidecar(box.runtime.dataset_path(fields["dataset_id"])))
        turns += [known_turn(sim.get("gripper_turn")) for sim in sims]
        if fields["continue_from"] is not None:
            with contextlib.suppress(OSError, ValueError, RuntimeError):
                run = _model_run(fields["continue_from"])
                turns.append(run and modelload.gripper_turn(run, box.runtime.datasets()))
        if any(sim.get("scene_id") not in (None, scene.scene_id) for sim in sims):
            raise ToolError(OTHER_TABLE)
        if any(turn not in (None, scene.gripper_turn) for turn in turns):
            raise ToolError(OTHER_TURN)

    def training_fields(args: SuggestTraining) -> dict[str, Any]:
        if args.dataset is None and args.continue_from is None:
            raise ToolError("Name a dataset, a training to go on from, or both.")
        fields: dict[str, Any] = {"steps": args.steps, "batch_size": args.batch_size}
        if args.continue_from is not None:
            run = _model_run(args.continue_from)
            if run is None:
                raise ToolError(NO_TRAINING)
            if not _has_model(run):
                raise ToolError(NO_MODEL)
            fields["continue_from"] = run["id"]
        if args.dataset is not None:
            fields.update(of(dataset(args.dataset)))
        return fields

    def card(args: SuggestTraining) -> Card:
        fields = {"dataset": None, "dataset_id": None, "size": None, "continue_from": None}
        fields |= training_fields(args)
        if fields["size"] is not None:
            fields["size"] = list(fields["size"])
        what = f'on "{args.dataset}"' if args.dataset else "for longer"
        if args.continue_from:
            what = f"{named_model(args.continue_from)} {what}"
        body = {**fields, "reason": plain(args.reason)}
        if args.experiment is not None:
            body["experiment"] = args.experiment
            with doing(lab, args.experiment, "training") as step:  # is it there?
                if step.one.end is not None:
                    raise ToolError(OVER)
                fits(fields, step.one.scene)
        return Card("training", f"Train {what}", body, warned(fields))

    def training_(args: SuggestTraining) -> Answer:
        if args.experiment is not None:  # its card is where a person decides
            raise ToolError(ONLY_PANEL)
        fields = training_fields(args)
        about = args.dataset or named_model(args.continue_from)
        made = box.add("training", args.reason, **fields)
        return told(made, f"{about}, {args.steps} steps", warned(fields))

    def episodes_(args: SuggestEpisodes) -> Answer:
        row, wanted = dataset(args.dataset), sorted(set(args.episodes))
        there = row.get("episodes")
        if there is None:
            raise ToolError(UNREADABLE)
        if wanted[-1] > there:
            raise ToolError(f"This dataset has {there} episodes.")
        made = box.add("episode_review", args.reason, episodes=wanted, **of(row))
        return told(made, f"{args.dataset}, {len(wanted)} episodes")

    def labels_(args: SuggestLabels) -> Answer:
        row = dataset(args.dataset)
        there = row.get("episodes")
        if there is None:
            raise ToolError(UNREADABLE)
        seen_episodes = set()
        wanted = []
        for label in args.labels:
            if label.episode > there:
                raise ToolError(f"This dataset has {there} episodes.")
            if label.episode in seen_episodes:
                raise ToolError(f"Episode {label.episode} is listed twice. Give it one label.")
            seen_episodes.add(label.episode)
            seen = plain(label.seen, "Say what you saw in seen, in one sentence.")
            if len(seen) > 200:
                raise ToolError("Keep seen to 200 characters.")
            wanted.append(label.model_copy(update={"seen": seen}))
        made = box.add("episode_labels", args.reason, labels=wanted, **of(row))
        assert made.labels
        return Answer(
            {
                "suggested": True,
                "labelled_in_all": len(made.labels),
                "episodes_in_dataset": there,
                "next": LABELS_NEXT,
            },
            link(made),
            note=f"{args.dataset}, {len(wanted)} labels",
        )

    def suggest(
        name: str, about: str, args: type[BaseModel], run: Callable, card: Callable | None = None
    ) -> Tool:
        return Tool(name, about, args, "act", run, read_only=False, card=card)

    return [
        suggest(
            "propose_training",
            "Leave a suggestion in the panel to train a model. It starts nothing and costs "
            "nothing: a person opens it, sees the price and decides. Say that when you leave one. "
            "A newer suggestion about the same data takes the place of yours before.",
            SuggestTraining,
            training_,
            card,
        ),
        suggest(
            "propose_episode_review",
            "Leave a suggestion in the panel to look at some episodes of a dataset. It deletes "
            "nothing: a person looks at them and decides.",
            SuggestEpisodes,
            episodes_,
        ),
        Tool(
            "propose_labels",
            "Suggest outcomes only for episodes you saw with episode_look. Completed needs visible "
            "evidence. Use failed when it failed, cut_short when recording ends during the task, "
            "and unsure when the outcome is not shown. Say what you saw. Labels are suggestions, "
            "nothing is deleted, and the person decides.",
            SuggestLabels,
            "act",
            labels_,
            read_only=False,
            pictures=True,
        ),
    ]
