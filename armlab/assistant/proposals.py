"""What AI apps suggest to a person. Nothing here is carried out: a person opens it in the panel,
where the same form, price and approval as always wait."""

from __future__ import annotations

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

from pydantic import BaseModel, ConfigDict, Field

from armlab import oscompat, training
from armlab.assistant.data import NO_DATASET, NO_TRAINING, SAME_NAME, UNREADABLE, listed
from armlab.assistant.registry import Answer, Tool, ToolError, caller
from armlab.jobs import _file_lock, mask_paths

if TYPE_CHECKING:
    from armlab.agent.runtime import AgentRuntime

log = logging.getLogger(__name__)

MOST = 20
REASON = 300
MOST_EPISODES = 50
FULL = f"{MOST} suggestions wait for a person already. Ask them to look at those first."
CHANGED = "No longer valid: what it is about was changed or deleted."
NOT_NOW = "Not known now: the setup is open or the arm is being changed."
NEXT = "Nothing has begun. A person finds it on Home and under Training, and decides."
NO_MODEL = "This training left no model to go on from."

Text = Annotated[str, Field(min_length=1, max_length=200)]
Whole = Annotated[int, Field(ge=1)]


class Proposal(BaseModel):
    """As it is in the file."""

    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    id: str = Field(pattern=r"^[0-9a-f]{12}$")
    kind: Literal["training", "episode_review"]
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


class SuggestEpisodes(_Args):
    dataset: Text = Field(description="The name from dataset_list.")
    episodes: list[Whole] = Field(
        min_length=1, max_length=MOST_EPISODES, description="Counted from 1."
    )


def _plain(text: str) -> str:
    """One line, without secrets and without signs that could turn or hide what stands there."""
    line = " ".join(text.split())
    line = " ".join("".join(c for c in line if c.isprintable()).split())
    if not line:
        raise ToolError("Say why, in one or two sentences.")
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


def _has_model(run: dict[str, Any]) -> bool:
    return run["output_state"] == "verified" or bool(run["checkpoint_step"])


def link(row: Proposal) -> str:
    def part(text: str | None) -> str:
        return quote(text or "", safe="")

    if row.kind == "episode_review":
        assert row.episodes
        return f"/#/datasets/{part(row.dataset_id)}/episodes/{row.episodes[0]}"  # from 1
    if row.continue_from is None:
        return f"/#/training/new/dataset/{part(row.dataset_id)}/{row.id}"
    how = "resume" if row.dataset is None else "finetune"
    return f"/#/training/new/{how}/{part(row.continue_from)}/{row.id}"


class Proposals:
    def __init__(self, file: Path, runtime: AgentRuntime) -> None:
        self.file, self._runtime = file, runtime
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
        return listed(self._runtime)

    def add(self, kind: str, reason: str, **fields: Any) -> Proposal:
        """The newer one of an app takes the place of its older one about the same thing."""
        row = Proposal(
            id=secrets.token_hex(6),
            kind=kind,
            by=caller.get(),
            created_at=time.time(),
            reason=_plain(reason),
            **fields,
        )

        def about(one: Proposal) -> tuple:
            return one.kind, one.by, one.dataset_id, one.continue_from

        with self._changing, _file_lock(self.file.with_suffix(".lock")):
            rows, damaged = self._read()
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


def tools(box: Proposals) -> list[Tool]:
    def dataset(name: str) -> dict[str, Any]:
        found = [row for row in box.datasets() if row["name"] == name and not row.get("linked")]
        if not found:
            raise ToolError(NO_DATASET)
        if len(found) > 1:
            raise ToolError(SAME_NAME)
        return found[0]

    def of(row: dict[str, Any]) -> dict[str, Any]:
        return {"dataset": row["name"], "dataset_id": row["dataset_id"], "size": _size(row)}

    def told(row: Proposal, about: str) -> Answer:
        return Answer({"suggested": True, "next": NEXT}, link(row), note=about)

    def training_(args: SuggestTraining) -> Answer:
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
        about = args.dataset or args.continue_from
        return told(box.add("training", args.reason, **fields), f"{about}, {args.steps} steps")

    def episodes_(args: SuggestEpisodes) -> Answer:
        row, wanted = dataset(args.dataset), sorted(set(args.episodes))
        there = row.get("episodes")
        if there is None:
            raise ToolError(UNREADABLE)
        if wanted[-1] > there:
            raise ToolError(f"This dataset has {there} episodes.")
        made = box.add("episode_review", args.reason, episodes=wanted, **of(row))
        return told(made, f"{args.dataset}, {len(wanted)} episodes")

    def suggest(name: str, about: str, args: type[BaseModel], run: Callable) -> Tool:
        return Tool(name, about, args, "act", run, read_only=False)

    return [
        suggest(
            "propose_training",
            "Leave a suggestion in the panel to train a model. It starts nothing and costs "
            "nothing: a person opens it, sees the price and decides. Say that when you leave one. "
            "A newer suggestion about the same data takes the place of yours before.",
            SuggestTraining,
            training_,
        ),
        suggest(
            "propose_episode_review",
            "Leave a suggestion in the panel to look at some episodes of a dataset. It deletes "
            "nothing: a person looks at them and decides.",
            SuggestEpisodes,
            episodes_,
        ),
    ]
