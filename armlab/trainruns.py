"""Start a training on Hugging Face Jobs and follow it. The panel and ``armlab train`` share this.

A start costs money, so it needs the approval of exactly the preview the user saw, and it is
sent once. If the answer is lost, the job is looked up by its run ID; nothing is sent again.
Three things are kept apart: how the job is doing, when that was last confirmed, and whether
the model really is on the Hub.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
import uuid
from pathlib import Path
from typing import Any

from pydantic import Field, ValidationError

from armlab import hfjobs, hub, training
from armlab.config import _Strict
from armlab.dataset_revision import commit_id, quick_status, transfer_history
from armlab.hfjobs import JobsError, NoAnswer, Rejected
from armlab.jobs import now
from armlab.jobs.manager import Refused, ReviewAgain
from armlab.training import FINISHED, RunStore, TrainSpec

# A job that Hugging Face still does not list after this time and this many answers was, as far as
# can be told, never created. It is looked for until no such job could be running any more.
LOST_AFTER_S = 600
LOST_LOOKUPS = 3
SEARCH_FOR_S = 25 * 3600
MODEL_WAIT_S = 120  # the files of a model may show up a moment after its job ended
JOBS_PAGE = f"{hfjobs.HUB}/settings/jobs"
STEP = re.compile(r"Training:[^\r\n]*?\|\s*(\d+)/(\d+)\s*\[")


class Options(_Strict):
    """What the user chooses. The data, the model name and the price are never theirs to send."""

    # Measured on 2026-12-22 with one 640x480 camera: a T4 does about 3.9 steps a second, so
    # these steps take about 3.6 hours. The rest of the time limit is a margin.
    steps: int = Field(default=50_000, strict=True, ge=1, le=500_000)
    batch_size: int = Field(default=8, strict=True, ge=1, le=256)
    flavor: str = Field(default="t4-small", max_length=41)
    minutes: int = Field(default=300, strict=True, ge=10, le=24 * 60)


def output_name(account: str, dataset: str, run_id: str) -> str:
    name = re.sub(r"[^A-Za-z0-9_]+", "-", dataset)[:60].strip("-_") or "dataset"
    return f"{account}/{name}-act-{run_id}"


def _plan(path: Path, options: dict[str, Any]) -> tuple[dict[str, Any], TrainSpec]:
    try:
        chosen = Options.model_validate(options)
    except ValidationError as exc:
        first = exc.errors()[0]
        name = ".".join(map(str, first["loc"])) or "options"
        raise ValueError(f"{name}: {first['msg']}") from None
    record = transfer_history(path).get("hub")
    record = record if isinstance(record, dict) and record.get("verified") is True else {}
    repo, revision = record.get("repo_id"), commit_id(record.get("revision"))
    if not isinstance(repo, str) or not hub.REPO_ID.fullmatch(repo) or ".." in repo:
        repo = None
    if repo is None or revision is None:
        raise Refused("Upload the dataset to Hugging Face first: training reads it from there.")
    who = hub.account()
    if who["state"] != "signed_in":
        raise Refused(who.get("reason") or "Hugging Face login needed")
    _no_unconfirmed(who["user"])
    flavor = next((f for f in hfjobs.hardware() if f.name == chosen.flavor), None)
    if flavor is None:
        raise Refused(f"Hugging Face offers no single GPU named {chosen.flavor!r} at a known price")
    cost = training.cost_cap(chosen.minutes, flavor.usd_per_minute)
    limit = training.load_limits().max_job_usd
    if cost > limit:
        raise Refused(
            f"This could cost up to ${cost}, over the limit of ${limit} for one training. Choose "
            "a shorter time limit or a smaller GPU, or change max_job_usd in training.yaml."
        )
    info = hfjobs.dataset_info(repo, revision)
    if problems := training.dataset_problems(info):
        raise Refused(f"This dataset cannot be trained: {'; '.join(problems)}")
    spec = TrainSpec(
        dataset=repo,
        revision=revision,
        output=output_name(who["user"], path.name, "0" * 12),  # its ID is known at the start
        steps=chosen.steps,
        batch_size=chosen.batch_size,
    )
    plan = {
        "account": who["user"],
        "dataset": repo,
        "revision": revision,
        "episodes": info.get("total_episodes"),
        "frames": info.get("total_frames"),
        "local_changes": quick_status(path) == "local_changes",
        "output": spec.output.removesuffix("0" * 12) + "…",
        "policy": spec.policy,
        "steps": spec.steps,
        "batch_size": spec.batch_size,
        "flavor": flavor.name,
        "hardware": flavor.title,
        "minutes": chosen.minutes,
        "usd_per_minute": str(flavor.usd_per_minute),
        "max_usd": str(cost),
        "digest": spec.digest(),
    }
    # Runs started since the preview make its approval stale: one approval, one job.
    started = [run["id"] for run in RunStore().list()]
    shown = json.dumps([plan, started], sort_keys=True)
    plan["approval"] = hashlib.sha256(shown.encode()).hexdigest()
    return plan, spec


def _no_unconfirmed(account: str) -> None:
    """A training that may be running unseen: starting another one could cost twice."""
    for run in RunStore().list():
        if run["account"] != account or run["job_id"] or run["state"] in FINISHED:
            continue
        run = refresh(run["id"])
        if run["job_id"] is None and run["state"] not in FINISHED:
            raise Refused(
                f"It is not confirmed yet whether training {run['id']} was started. Wait a few "
                f"minutes and check it on the Jobs page, or look at {JOBS_PAGE}"
            )


def preview(path: Path, options: dict[str, Any]) -> dict[str, Any]:
    """What a start would do and cost at most. Changes nothing."""
    return _plan(path, options)[0]


def start(path: Path, options: dict[str, Any], approval: str) -> dict[str, Any]:
    store = RunStore()
    with store.lock() as free:
        if not free:
            raise Refused("another training is being started")
        plan, spec = _plan(path, options)
        if plan["approval"] != approval:
            raise ReviewAgain("The price, account, data or runs changed — review again")
        run_id = uuid.uuid4().hex[:12]
        spec = spec.model_copy(update={"output": output_name(plan["account"], path.name, run_id)})
        hfjobs.create_model(spec.output)
        run = store.new(
            run_id=run_id,
            spec=spec,
            dataset=path.name,
            account=plan["account"],
            flavor=plan["flavor"],
            minutes=plan["minutes"],
            max_usd=plan["max_usd"],
        )
        try:
            remote = hfjobs.submit(
                run_id=run_id,
                image=training.IMAGE,
                command=spec.command(),
                flavor=plan["flavor"],
                minutes=plan["minutes"],
                namespace=plan["account"],
            )
        except Rejected as exc:
            _finish(store, run_id, "failed", message=str(exc))
            raise
        except NoAnswer as exc:
            store.change(run_id, state="submission_unknown", check_error=str(exc))
            return _look_up(store, run)
        try:
            return _attach(store, run_id, remote)
        except OSError as exc:  # a full disk must not read as "not started"
            raise RuntimeError(
                f"The training was started, but this could not be saved here ({exc}). "
                f"Follow job {remote.id} at {remote.url or JOBS_PAGE}"
            ) from exc


def _finish(store: RunStore, run_id: str, state: str, **more: Any) -> dict[str, Any]:
    return store.change(run_id, state=state, finished_at=now(), finished_unix=time.time(), **more)


def _attach(store: RunStore, run_id: str, remote: hfjobs.RemoteJob) -> dict[str, Any]:
    """The job of this run is known now, perhaps after it was taken for lost."""
    store.change(
        run_id,
        job_id=remote.id,
        url=remote.url,
        state="scheduling",
        lost=False,
        finished_at=None,
        finished_unix=None,
    )
    return _update(store, run_id, remote)


def _update(
    store: RunStore, run_id: str, remote: hfjobs.RemoteJob, step: int | None = None
) -> dict[str, Any]:
    known = {"message": remote.message, "checked_at": now(), "check_error": None}
    if step:
        known["step"] = step
    if remote.stage in FINISHED:
        return _finish(store, run_id, remote.stage, **known)
    if remote.stage:
        known["state"] = remote.stage
    return store.change(run_id, **known)


def _age_s(run: dict[str, Any], since: str) -> float:
    return time.time() - (run.get(f"{since}_unix") or time.time())


def _look_up(store: RunStore, run: dict[str, Any]) -> dict[str, Any]:
    """Whether a submission without an answer became a job. Caller holds the store lock."""
    try:
        remote = hfjobs.find(run["id"], run["account"])
    except JobsError as exc:
        return store.change(run["id"], state="submission_unknown", check_error=str(exc))
    if remote:
        return _attach(store, run["id"], remote)
    seen = {"checked_at": now(), "check_error": None, "empty_lookups": run["empty_lookups"] + 1}
    if seen["empty_lookups"] < LOST_LOOKUPS or _age_s(run, "created") <= LOST_AFTER_S:
        return store.change(run["id"], state="submission_unknown", **seen)
    message = "Hugging Face lists no job for this training: it was not started"
    return _finish(store, run["id"], "failed", message=message, lost=True, **seen)


def needs_refresh(run: dict[str, Any]) -> bool:
    if run["job_id"] is None and run["state"] in FINISHED:
        return bool(run.get("lost")) and _age_s(run, "created") < SEARCH_FOR_S
    return run["state"] not in FINISHED or run["output_state"] == "pending"


def refresh(run_id: str) -> dict[str, Any]:
    """Ask Hugging Face about one run. A failed question changes nothing but ``check_error``."""
    store = RunStore()
    run = store.get(run_id)
    if not needs_refresh(run):
        return run
    if run["job_id"] is None:
        with store.lock() as free:  # held by a start: that one is still waiting for its answer
            run = store.get(run_id)
            if free and run["job_id"] is None:
                run = _look_up(store, run)
        if run["job_id"] is None:
            return run
    if run["state"] not in FINISHED:
        try:
            remote = hfjobs.inspect(run["job_id"], run["account"])
        except JobsError as exc:
            return store.change(run_id, check_error=str(exc))
        run = _update(store, run_id, remote, None if remote.stage == "scheduling" else _step(run))
    if run["state"] in FINISHED and run["output_state"] == "pending":
        run = _check_model(store, run)
    return run


def _step(run: dict[str, Any]) -> int | None:
    try:
        text = hfjobs.log_tail(run["job_id"], run["account"], 20)
    except JobsError:
        return None
    steps = [int(done) for done, total in STEP.findall(text) if int(total) == run["spec"]["steps"]]
    return max(steps, default=None)


def _check_model(store: RunStore, run: dict[str, Any]) -> dict[str, Any]:
    """A job may end well and still leave no model behind: only the Hub can tell. ``missing`` is
    final, so it needs a repository that was read; no answer or a refusal leaves it open."""
    try:
        revision = hfjobs.model_revision(run["spec"]["output"])
    except JobsError as exc:
        return store.change(run["id"], check_error=str(exc))
    if revision:
        return store.change(
            run["id"], output_state="verified", output_revision=revision, check_error=None
        )
    if _age_s(run, "finished") > MODEL_WAIT_S:
        return store.change(run["id"], output_state="missing", check_error=None)
    return run


def public(run: dict[str, Any]) -> dict[str, Any]:
    """What the panel shows of a run."""
    keys = "id dataset account flavor minutes max_usd state message url step output_state"
    keys += " output_revision created_at checked_at check_error finished_at"
    spec = run["spec"]
    return {
        **{key: run.get(key) for key in keys.split()},
        "open": needs_refresh(run),
        "steps": spec["steps"],
        "revision": spec["revision"],
        "output": spec["output"],
        "output_url": f"{hfjobs.HUB}/{spec['output']}",
    }


def cancel(run_id: str) -> dict[str, Any]:
    run = RunStore().get(run_id)
    if run["state"] in FINISHED:
        raise Refused("this training is over")
    if run["job_id"] is None:
        run = refresh(run_id)
    if run["job_id"] is None:
        raise Refused(f"It is not known whether this job was created. Check {JOBS_PAGE}")
    try:
        hfjobs.cancel(run["job_id"], run["account"])
    except JobsError:
        run = refresh(run_id)
        if run["state"] in FINISHED:  # it ended on its own meanwhile
            return run
        raise
    return refresh(run_id)


def log_tail(run_id: str, lines: int = 200) -> str:
    run = RunStore().get(run_id)
    if run["job_id"] is None:
        return ""
    return hfjobs.log_tail(run["job_id"], run["account"], max(1, min(lines, 1000)))
