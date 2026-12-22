"""What a training is (its recipe), what it may cost, and the record of each run.

No network here: ``armlab.hfjobs`` talks to Hugging Face, ``armlab.trainruns`` joins the two.
The recipe holds nothing about the machine that runs it, so the same one fits another GPU or,
later, a notebook.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from decimal import ROUND_CEILING, Decimal
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator

from armlab import oscompat, paths
from armlab.config import _Strict
from armlab.dataset_revision import commit_id
from armlab.hub import REPO_ID
from armlab.jobs import _file_lock, now

# The environment on the training machine. LeRobot publishes only moving `latest` images, so
# the packages are installed by uv: an exact LeRobot, and nothing published after this date.
LEROBOT = "lerobot[training]==0.7.1"
PACKAGES_BEFORE = "2026-12-20"
IMAGE = "ghcr.io/astral-sh/uv:0.11.26-python3.12-trixie"
CHECKPOINT_STEPS = 10_000  # one ACT checkpoint takes about 600 MB on the Hub

ACTIVE = ("submitting", "submission_unknown", "scheduling", "running")
FINISHED = ("done", "failed", "cancelled")


class TrainSpec(_Strict):
    dataset: str  # Hub repository of the data
    revision: str  # its exact commit
    output: str  # Hub repository of the model
    policy: Literal["act"] = "act"
    steps: int = Field(strict=True, ge=1, le=500_000)
    batch_size: int = Field(default=8, strict=True, ge=1, le=256)
    save_freq: int = Field(default=0, strict=True, ge=1)
    seed: int = Field(default=1000, strict=True, ge=0)
    # Steps between two printed losses. The default is LeRobot's: runs from before this was sent.
    log_freq: int = Field(default=200, strict=True, ge=1)

    @model_validator(mode="before")
    @classmethod
    def _checkpoints(cls, data: Any) -> Any:
        if isinstance(data, dict) and "save_freq" not in data and type(data.get("steps")) is int:
            return {**data, "save_freq": max(1, min(CHECKPOINT_STEPS, data["steps"]))}
        return data

    @field_validator("dataset", "output")
    @classmethod
    def _repo(cls, value: str) -> str:
        if not REPO_ID.fullmatch(value) or ".." in value:
            raise ValueError("a repository looks like user-or-organisation/name")
        return value

    @field_validator("revision")
    @classmethod
    def _commit(cls, value: str) -> str:
        if commit_id(value) is None:
            raise ValueError("revision: a full commit ID")
        return value

    def train_args(self) -> list[str]:
        """The options of ``lerobot-train``."""
        return [
            f"--dataset.repo_id={self.dataset}",
            f"--dataset.revision={self.revision}",
            "--dataset.video_backend=pyav",  # brings its own ffmpeg; torchcodec needs the system's
            f"--policy.type={self.policy}",
            "--policy.device=cuda",
            f"--policy.repo_id={self.output}",
            "--policy.private=true",
            "--policy.push_to_hub=true",
            f"--steps={self.steps}",
            f"--batch_size={self.batch_size}",
            f"--save_freq={self.save_freq}",
            "--save_checkpoint_to_hub=true",  # what a run that hits its time limit leaves behind
            f"--seed={self.seed}",
            f"--log_freq={self.log_freq}",
            "--trackio.enable=false",  # on by default: opens a Space in the user's account
        ]

    def command(self) -> list[str]:
        launcher = ["uv", "run", "--no-project", "--python", "3.12"]
        packages = ["--exclude-newer", PACKAGES_BEFORE, "--with", LEROBOT]
        return [*launcher, *packages, "lerobot-train", *self.train_args()]

    def digest(self) -> str:
        """Same data, settings and packages: same digest, wherever it runs or is stored."""
        recipe = self.model_dump(exclude={"output", "log_freq"})
        text = json.dumps([recipe, LEROBOT, PACKAGES_BEFORE], sort_keys=True)
        return hashlib.sha256(text.encode()).hexdigest()


def log_every(steps: int) -> int:
    """Often enough for a curve of a short training, and never less often than LeRobot does. From
    a thousand steps on the log rounds the step, and only the bar beside it, which may be some
    steps behind, tells which one it was: the losses must be further apart than that."""
    return max(50 if steps >= 1000 else 1, min(200, steps // 50))


def cost_cap(minutes: int, usd_per_minute: Decimal) -> Decimal:
    """The most a run can cost: its whole time limit, rounded up to a cent (no storage)."""
    if type(minutes) is not int or minutes < 1:
        raise ValueError("the time limit must be at least one minute")
    if not usd_per_minute.is_finite() or usd_per_minute <= 0:
        raise ValueError("the price is not known")
    return (minutes * usd_per_minute).quantize(Decimal("0.01"), rounding=ROUND_CEILING)


class Limits(_Strict):
    max_job_usd: Decimal = Field(default=Decimal(5), gt=0)


def limits_file() -> Path:
    return paths.config_dir() / "training.yaml"


def load_limits() -> Limits:
    try:
        data = yaml.safe_load(limits_file().read_text(encoding="utf-8"))
        return Limits.model_validate({} if data is None else data)
    except FileNotFoundError:
        return Limits()
    except (yaml.YAMLError, UnicodeError, ValidationError):
        raise ValueError("training.yaml must hold only `max_job_usd: <US dollars>`") from None


def _size(feature: Any, kinds: tuple[str, ...], length: int) -> list[int] | None:
    """The shape of a feature as LeRobot reads it, or None when it could not."""
    if not isinstance(feature, dict) or feature.get("dtype") not in kinds:
        return None
    shape = feature.get("shape")
    if not isinstance(shape, list) or len(shape) != length:
        return None
    return shape if all(type(n) is int and n > 0 for n in shape) else None


def dataset_problems(info: Any) -> list[str]:
    """Why ACT cannot learn from a dataset with this ``meta/info.json`` (empty: it can). What
    LeRobot would stumble over must be found here: there it has already cost money."""
    if not isinstance(info, dict) or info.get("codebase_version") != "v3.0":
        return ["the dataset is not in the LeRobot v3.0 format"]
    problems = []
    features = info.get("features")
    features = features if isinstance(features, dict) else {}
    counts = [info.get("total_frames"), info.get("total_episodes")]
    if not all(type(n) is int and n > 0 for n in counts):
        problems.append("the dataset is empty")
    for name in ("observation.state", "action"):
        if name not in features:
            problems.append(f"the dataset has no {name}")
        elif _size(features[name], ("float32", "float64"), 1) is None:
            problems.append(f"{name} has no usable type and shape")
    sizes = []
    for name, feature in features.items():
        if not name.startswith("observation.image"):
            continue
        sizes.append(_size(feature, ("video", "image"), 3))
        names = feature.get("names") if isinstance(feature, dict) else None
        if sizes[-1] is None or not isinstance(names, list) or len(names) != 3:
            problems.append(f"{name} has no usable type, shape and names")
    if not sizes:
        problems.append("the dataset has no camera")
    elif any(size != sizes[0] for size in sizes):
        problems.append("ACT needs all cameras to record the same size")
    return problems


class _Record(BaseModel):
    """What the rest of the code relies on in the record of a run."""

    id: str
    dataset: str
    account: str
    spec: TrainSpec
    flavor: str
    minutes: int
    max_usd: str | None = Field(pattern=r"^\d+(\.\d+)?$")
    state: Literal["submitting", "submission_unknown", "scheduling", "running",
                   "done", "failed", "cancelled"]  # fmt: skip
    lost: bool
    empty_lookups: int
    empty_unix: float | None
    message: str | None
    job_id: str | None = Field(pattern=r"^[0-9a-f]{24}$")
    url: str | None = Field(pattern=r"^https://huggingface\.co/jobs/[A-Za-z0-9._/-]+$")
    step: int | None
    output_state: Literal["pending", "verified", "missing"]
    output_revision: str | None
    created_at: str
    finished_unix: float | None
    checked_at: str | None
    check_error: str | None
    finished_at: str | None
    # From here on: not in the records of earlier versions, so each has a default.
    price: str | None = Field(default=None, pattern=r"^\d+(\.\d+)?$")  # US dollars a minute
    started_unix: float | None = Field(default=None, allow_inf_nan=False)
    ended_unix: float | None = Field(default=None, allow_inf_nan=False)  # as the service says
    environment: str | None = None
    # What the log said last. A loss of None at a known step: it was not a number.
    loss: float | None = Field(default=None, allow_inf_nan=False)
    loss_step: int | None = None
    seconds_left: float | None = Field(default=None, allow_inf_nan=False)  # at measured_unix
    measured_unix: float | None = Field(default=None, allow_inf_nan=False)
    history_open: bool = False  # the whole log is still to be read once, after the end
    whole_unix: float | None = Field(default=None, allow_inf_nan=False)  # when last asked for
    read_to: int = 0  # up to this step the history holds every loss that the log has


class RunStore:
    """One JSON file per run in ``<state>/training``. Apart from the local job queue: a training
    goes on elsewhere, whatever happens to a process of this computer."""

    def __init__(self, folder: Path | None = None) -> None:
        self.folder = folder or paths.state_dir() / "training"

    def _file(self, run_id: str) -> Path:
        if not isinstance(run_id, str) or not re.fullmatch(r"[0-9a-f]{12}", run_id):
            raise KeyError(run_id)
        return self.folder / f"{run_id}.json"

    @contextmanager
    def lock(self) -> Iterator[bool]:
        """Held while a run is started: the panel and a terminal cannot both start one. Yields
        False at once when another process or request holds it."""
        with _file_lock(self.folder / ".lock", blocking=False) as free:
            yield free

    def new(
        self,
        *,
        spec: TrainSpec,
        dataset: str,
        account: str,
        flavor: str,
        minutes: int,
        run_id: str | None = None,
        max_usd: str | None = None,
        price: str | None = None,
    ) -> dict[str, Any]:
        run = {
            "id": run_id or uuid.uuid4().hex[:12],
            "dataset": dataset,
            "account": account,
            "spec": spec.model_dump(),
            "digest": spec.digest(),
            "flavor": flavor,
            "minutes": minutes,
            "max_usd": max_usd,
            "price": price,
            "environment": f"{LEROBOT}, packages before {PACKAGES_BEFORE}",
            "state": "submitting",
            "lost": False,  # failed only because Hugging Face lists no such job
            "empty_lookups": 0,
            "empty_unix": None,
            "message": None,
            "job_id": None,
            "url": None,
            "step": None,
            "output_state": "pending",
            "output_revision": None,
            "created_at": now(),
            "started_unix": None,
            "ended_unix": None,
            "loss": None,
            "loss_step": None,
            "seconds_left": None,
            "measured_unix": None,
            "history_open": True,
            "whole_unix": None,
            "read_to": 0,
            "finished_unix": None,  # for ages: local time jumps with the clock change
            "checked_at": None,
            "check_error": None,
            "finished_at": None,
        }
        self.write(run)
        return run

    def write(self, run: dict[str, Any]) -> None:
        # durable: after a power cut this record is all that tells of a job being paid for
        text = json.dumps(run, indent=2, ensure_ascii=False)
        oscompat.atomic_write_text(self._file(run["id"]), text)

    def change(self, run_id: str, **changes: Any) -> dict[str, Any]:
        """Write what was learned about a run into its record as it is now. The panel, other tabs
        and a terminal ask at the same time, and a slow answer must not undo a later one."""
        with _file_lock(self.folder / ".write"):
            run = self.get(run_id)
            if run["state"] in FINISHED and "job_id" not in changes:
                for key in ("state", "message", "finished_at", "finished_unix"):
                    changes.pop(key, None)
            if run["state"] == "running" and changes.get("state") == "scheduling":
                del changes["state"]
            if (changes.get("step") or 0) < (run["step"] or 0):
                changes.pop("step", None)
            if (changes.get("loss_step") or 0) < (run["loss_step"] or 0):
                for key in ("loss", "loss_step", "seconds_left", "measured_unix"):
                    changes.pop(key, None)
            if not run["history_open"]:
                changes.pop("history_open", None)
            if run["output_state"] == "verified":
                changes.pop("output_state", None)
                changes.pop("output_revision", None)
            run.update(changes)
            self.write(run)
            return run

    def get(self, run_id: str) -> dict[str, Any]:
        file = self._file(run_id)
        for attempt in range(10):
            try:
                run = json.loads(file.read_text(encoding="utf-8"))
                known = _Record.model_validate(run).model_dump()
                if known["id"] == run_id:
                    return {**run, **known}  # with what an earlier version did not write
                break
            except (FileNotFoundError, ValidationError):
                break
            except (OSError, ValueError):  # Windows refuses a read while the file is replaced
                time.sleep(0.01 * (attempt + 1))
        raise KeyError(run_id)

    def _read(self) -> tuple[list[dict[str, Any]], list[str]]:
        try:
            names = sorted(n for n in os.listdir(self.folder) if n.endswith(".json"))
        except FileNotFoundError:
            names = []
        runs, damaged = [], []
        for name in names:
            try:
                runs.append(self.get(name.removesuffix(".json")))
            except KeyError:
                damaged.append(name)
        return sorted(runs, key=lambda r: (r["created_at"], r["id"]), reverse=True), damaged

    def list(self) -> list[dict[str, Any]]:
        """All runs that can be read, newest first."""
        return self._read()[0]

    def unreadable(self) -> list[str]:
        """Files of runs that cannot be read: a paid job may be behind each."""
        return self._read()[1]
