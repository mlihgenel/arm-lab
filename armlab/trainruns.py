"""Start a training on Hugging Face Jobs and follow it. The panel and ``armlab train`` share this.

A start costs money, so it needs the approval of exactly the preview the user saw, and it is
sent once. If the answer is lost, the job is looked up by its run ID; nothing is sent again.
Three things are kept apart: how the job is doing, when that was last confirmed, and whether
the model really is on the Hub.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import time
import uuid
from contextlib import nullcontext, suppress
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from pydantic import Field, ValidationError

from armlab import hfjobs, hub, hublogin, policykinds, training, trainmetrics
from armlab.config import _Strict
from armlab.dataset_revision import commit_id, quick_status, transfer_history
from armlab.hfjobs import JobsError, NoAnswer, NotFound, Rejected
from armlab.jobs import now
from armlab.jobs.manager import Refused, ReviewAgain
from armlab.training import FINISHED, RunStore, TrainSpec

# A job that is missing from this many answers of Hugging Face, each this long after the last, was
# as far as can be told never created: ten minutes, or five if the clock jumps in between. It is
# still looked for until no such job could be running any more.
LOST_LOOKUPS = 3
LOOKUP_GAP_S = 300
SEARCH_FOR_S = 25 * 3600
WHOLE_LOG_GAP_S = 300
HISTORY_WAIT_S = 3600  # how long losses that should be in the log of an ended job are looked for
MODEL_WAIT_S = 120  # the files of a model may show up a moment after its job ended
QUEUE_S = 3600  # what a job may wait for its machine; its time limit only starts there
JOBS_PAGE = f"{hfjobs.HUB}/settings/jobs"
LOG_LINES = 200  # each question; the whole log only when these do not follow on what is known
ESTIMATE_FOR_S = 300  # how long what was measured says anything about the time that is left
ENDING_S = 60  # after the last step the model is still to be sent to the Hub
MAX_SEED = 2**32 - 1  # LeRobot passes this to numpy.random.seed


class MaybeStarted(RuntimeError):
    """A paid job was or may have been started, and this computer could not write that down."""


class Options(_Strict):
    """What the user chooses. The data, the model name and the price are never theirs to send."""

    # Measured on 2026-12-22 with one 640x480 camera: a T4 does about 3.9 steps a second, so
    # these steps take about 3.6 hours. The rest of the time limit is a margin.
    steps: int = Field(default=50_000, strict=True, ge=1, le=500_000)
    batch_size: int = Field(default=8, strict=True, ge=1, le=256)
    flavor: str = Field(default="t4-small", max_length=41)
    minutes: int = Field(default=300, strict=True, ge=10, le=24 * 60)


def output_name(account: str, dataset: str, run_id: str, policy: str = "act") -> str:
    tag = policykinds.kind(policy).name
    name = re.sub(r"[^A-Za-z0-9_]+", "-", dataset)[:60].strip("-_") or "dataset"
    return f"{account}/{name}-{tag}-{run_id}"


def _uploaded(path: Path) -> tuple[str, str]:
    """Where the data of this folder is on the Hub, and its commit there."""
    record = transfer_history(path).get("hub")
    record = record if isinstance(record, dict) and record.get("verified") is True else {}
    repo, revision = record.get("repo_id"), commit_id(record.get("revision"))
    if not isinstance(repo, str) or not hub.REPO_ID.fullmatch(repo) or ".." in repo:
        repo = None
    if repo is None or revision is None:
        raise Refused("Upload the dataset to Hugging Face first: training reads it from there.")
    return repo, revision


def _ended(old: dict[str, Any], starting: bool) -> dict[str, Any]:
    """The training that another one starts from, as it is now. It must be over."""
    if old["state"] not in FINISHED or old["output_state"] == "pending":
        old = refresh(old["id"], starting)
    if old["state"] not in FINISHED:
        why = f" ({old['check_error']})" if old["check_error"] else ""
        raise Refused(f"Training {old['id']} is not over, as far as is known{why}")
    return old


def loadable(repo: str, commit: str, names: frozenset[str], folder: str = "") -> list[str]:
    """The files that make up a model. LeRobot also loads the statistics that the processors of a
    model name. Without them it stops, on a machine that is paid for."""
    files = [folder + "config.json", folder + "model.safetensors"]
    for path in files:
        if path not in names:
            raise Refused(f"The model in {repo} is not complete: {path} is missing")
    for name in training.PROCESSOR_FILES:
        path = folder + name
        if path not in names:
            raise Refused(f"The model in {repo} is not complete: {path} is missing")
        states = training.processor_states(hfjobs.model_json(repo, commit, path))
        if states is None:
            raise Refused(f"The model in {repo} is not complete: {path} cannot be read")
        for state in states:
            if folder + state not in names:
                raise Refused(f"The model in {repo} is not complete: {folder + state} is missing")
        files += [path, *(folder + state for state in states)]
    return files


def _resume(old: dict[str, Any], steps: int) -> dict[str, Any]:
    """Go on from the newest checkpoint of this training. LeRobot cannot be told which one."""
    if old["spec"]["seed"] > MAX_SEED:
        raise Refused(f"The training seed exceeds {MAX_SEED}")
    output = old["spec"]["output"]
    commit, names = hfjobs.model_files(output)
    found = training.latest_checkpoint(names)
    if found is None:
        raise Refused(f"There is no checkpoint in {output} to go on from")
    folder, step, missing = found
    if missing:
        raise Refused(f"The newest checkpoint in {output} is not complete: {missing[0]} is missing")
    if steps <= step:
        raise ValueError(f"steps: {step} are done already; choose a higher total")
    folder += "/pretrained_model/"
    loadable(output, commit, names, folder)
    # LeRobot prefers the root settings when present, even for a nested checkpoint.
    for path in (folder + "train_config.json", "train_config.json"):
        if path in names:
            trained = hfjobs.model_json(output, commit, path)
            if differs := training.origin_problems(trained, old["spec"]):
                raise Refused(
                    f"{path} in {output} is from another training than {old['id']}: "
                    f"different {', '.join(differs)}"
                )
    return {
        "start": "resume",
        "parent": output,
        "parent_revision": commit,
        "base_step": step,
        "seed": old["spec"]["seed"],
    }


def _finetune(old: dict[str, Any], info: dict[str, Any]) -> dict[str, Any]:
    """Start from the finished model of this training, with other data."""
    output, commit = old["spec"]["output"], old["output_revision"]
    if old["output_state"] != "verified" or commit is None:
        raise Refused(f"There is no finished model in {output} to start from")
    loadable(output, commit, hfjobs.model_files(output, commit)[1])
    policy = policykinds.kind(old["spec"]["policy"])
    if problems := policy.model_problems(hfjobs.model_json(output, commit, "config.json"), info):
        raise Refused(f"This dataset does not fit the model: {'; '.join(problems)}")
    return {"start": "finetune", "parent": output, "parent_revision": commit}


def _plan(
    path: Path | None, options: dict[str, Any], starting: bool = False, parent: str | None = None
) -> tuple[dict[str, Any], TrainSpec]:
    """``parent``: the run to go on from. Without a path with its own data, or else with this."""
    try:
        chosen = Options.model_validate(options)
    except ValidationError as exc:
        first = exc.errors()[0]
        name = ".".join(map(str, first["loc"])) or "options"
        raise ValueError(f"{name}: {first['msg']}") from None
    old = None if parent is None else RunStore().get(parent)
    batch_size = chosen.batch_size
    if path is not None:
        repo, revision = _uploaded(path)
    elif old is not None:
        repo, revision = old["spec"]["dataset"], old["spec"]["revision"]
        batch_size = old["spec"]["batch_size"]
        if options.get("batch_size", batch_size) != batch_size:
            raise ValueError(f"batch_size: a training that goes on keeps its {batch_size}")
    else:
        raise ValueError("choose a dataset, or a training to go on from")
    hfjobs.check_client()
    who = hub.account()
    if who["state"] != "signed_in":
        raise Refused(who.get("reason") or "Hugging Face login needed")
    until = hublogin.valid_until()  # the job sends its model with the login of now
    if until is not None and until < time.time() + chosen.minutes * 60 + QUEUE_S:
        raise Refused(
            f"The Hugging Face login may stop working on {_local(until)[:16]}, before this "
            "training would end, and its model would be lost. Sign in again (Settings, Hugging "
            "Face, or `hf auth login`), or choose a shorter time limit."
        )
    if old is not None:
        if old["account"].casefold() != who["user"].casefold():
            raise Refused(f"Training {old['id']} belongs to another account: {old['account']}")
        old = _ended(old, starting)
    maybe_running = _unconfirmed(who["user"], starting)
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
    policy = policykinds.kind(old["spec"]["policy"] if old is not None else "act")
    if problems := policy.dataset_problems(info):
        raise Refused(f"This dataset cannot be trained: {'; '.join(problems)}")
    origin: dict[str, Any] = {}
    if old is not None:
        origin = _resume(old, chosen.steps) if path is None else _finetune(old, info)
    name = old["dataset"] if path is None else path.name
    spec = TrainSpec(
        dataset=repo,
        revision=revision,
        output=output_name(who["user"], name, "0" * 12, policy.name),  # ID is known at the start
        policy=policy.name,
        steps=chosen.steps,
        batch_size=batch_size,
        log_freq=training.log_every(chosen.steps, origin.get("base_step", 0)),
        **origin,
    )
    plan = {
        "account": who["user"],
        "name": name,
        "dataset": repo,
        "revision": revision,
        "start": spec.start,
        "parent": parent,
        "parent_model": spec.parent,
        "parent_revision": spec.parent_revision,
        "base_step": spec.base_step,
        "episodes": info.get("total_episodes"),
        "frames": info.get("total_frames"),
        "local_changes": path is not None and quick_status(path) == "local_changes",
        "maybe_running": maybe_running,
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
    # Runs started or found since the preview make its approval stale: one approval, one job.
    started = [(run["id"], run["job_id"]) for run in RunStore().list()]
    shown = json.dumps([plan, started], sort_keys=True)
    plan["approval"] = hashlib.sha256(shown.encode()).hexdigest()
    return plan, spec


def _unconfirmed(account: str, starting: bool) -> list[str]:
    """Trainings that may be running unseen: starting another one could cost twice. Refuses while
    that is open; returns those that were most likely not started, for the user to know."""
    store = RunStore()
    if damaged := store.unreadable():
        raise Refused(
            f"The record of an earlier training cannot be read: {store.folder / damaged[0]}. Its "
            f"job may still be running: look at {JOBS_PAGE}, then move the file away."
        )
    lost = []
    for run in store.list():
        if run["account"] != account or run["job_id"] or not needs_refresh(run):
            continue
        run = refresh(run["id"], starting)
        if run["job_id"]:
            continue
        if run["state"] not in FINISHED or run["check_error"]:
            raise Refused(
                f"It is not confirmed yet whether training {run['id']} was started. Wait a few "
                f"minutes and check it on the Training page, or look at {JOBS_PAGE}"
            )
        lost.append(run["id"])
    return lost


def preview(
    path: Path | None, options: dict[str, Any], parent: str | None = None
) -> dict[str, Any]:
    """What a start would do and cost at most. Starts and pays for nothing."""
    return _plan(path, options, parent=parent)[0]


def start(
    path: Path | None,
    options: dict[str, Any],
    approval: str,
    parent: str | None = None,
    card: str | None = None,
) -> dict[str, Any]:
    """``card``: the one in a chat with which a person approved it, to find it again by."""
    store = RunStore()
    with store.lock() as free:
        if not free:
            raise Refused("another training is being started")
        plan, spec = _plan(path, options, starting=True, parent=parent)
        if plan["approval"] != approval:
            raise ReviewAgain("The price, account, data or runs changed — review again")
        run_id = uuid.uuid4().hex[:12]
        output = output_name(plan["account"], plan["name"], run_id, spec.policy)
        spec = spec.model_copy(update={"output": output})
        hfjobs.create_model(spec.output)
        run = store.new(
            run_id=run_id,
            spec=spec,
            dataset=plan["name"],
            account=plan["account"],
            flavor=plan["flavor"],
            minutes=plan["minutes"],
            max_usd=plan["max_usd"],
            price=plan["usd_per_minute"],
            card=card,
        )
        try:
            remote = hfjobs.submit(
                run_id=run_id,
                image=training.IMAGE,
                command=spec.command(),
                flavor=plan["flavor"],
                minutes=plan["minutes"],
                namespace=plan["account"],
                recipe=spec.model_dump_json(),
            )
        except Rejected as exc:
            with suppress(OSError, KeyError):  # why it was refused matters more
                _finish(store, run_id, "failed", message=str(exc))
            raise
        except NoAnswer as exc:
            try:
                store.change(run_id, state="submission_unknown", check_error=str(exc))
                return _look_up(store, run)
            except (OSError, KeyError) as error:
                raise MaybeStarted(
                    f"Hugging Face did not answer, and this could not be saved here ({error}). The "
                    f"training may be running: look at {JOBS_PAGE} before starting it again."
                ) from exc
        try:
            return _attach(store, run_id, remote)
        except (OSError, KeyError) as exc:  # a full disk must not read as "not started"
            raise MaybeStarted(
                f"The training was started, but this could not be saved here ({exc}). "
                f"Follow job {remote.id} at {remote.url or JOBS_PAGE}"
            ) from exc


def discover() -> int:
    """Add the trainings that other computers of this account started. Only reads at Hugging Face,
    and changes no record that is here. Returns how many could not be read, such as those of a
    newer arm-lab."""
    who = hub.account()
    if who["state"] != "signed_in":
        raise Refused(who.get("reason") or "Hugging Face login needed")
    store, unknown = RunStore(), 0
    for found in hfjobs.trainings(who["user"]):
        try:
            _import(store, found, who["user"])
        except (ValueError, KeyError, RecursionError):
            unknown += 1
    return unknown


def _import(store: RunStore, found: hfjobs.Training, account: str) -> None:
    spec = TrainSpec.model_validate_json(found.recipe)
    if spec.seed > MAX_SEED:
        raise ValueError("invalid training seed")
    job = found.job
    if not re.fullmatch(r"[0-9a-f]{12}", found.run_id) or not found.flavor:
        raise ValueError("not a training of arm-lab")
    if spec.output.split("/")[0].casefold() != account.casefold():
        raise ValueError("the model of another account")
    tag = policykinds.kind(spec.policy).name
    if not spec.output.endswith(f"-{tag}-{found.run_id}"):  # see output_name
        raise ValueError("the model of another training")
    if None in (found.minutes, found.created_unix, job.stage):
        raise ValueError("not enough is known about it")
    ended = job.stage in FINISHED
    ended_unix = (job.finished_unix or found.created_unix) if ended else None
    store.new(
        imported=True,
        run_id=found.run_id,
        spec=spec,
        dataset=spec.dataset.split("/")[1],
        account=account,
        flavor=found.flavor,
        minutes=found.minutes,
        environment=None,
        job_id=job.id,
        url=job.url,
        state=job.stage,
        message=job.message,
        created_at=_local(found.created_unix),
        started_unix=job.started_unix,
        ended_unix=job.finished_unix,
        finished_unix=ended_unix,
        finished_at=_local(ended_unix) if ended else None,
    )


def _local(unix: float) -> str:
    return datetime.fromtimestamp(unix).isoformat(timespec="seconds")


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
    store: RunStore, run_id: str, remote: hfjobs.RemoteJob, **learned: Any
) -> dict[str, Any]:
    known = {"message": remote.message, "checked_at": now(), "check_error": None, **learned}
    if remote.started_unix is not None:
        known["started_unix"] = remote.started_unix
    if remote.finished_unix is not None:
        known["ended_unix"] = remote.finished_unix
    if remote.stage in FINISHED:
        return _finish(store, run_id, remote.stage, **known)
    if remote.stage:
        known["state"] = remote.stage
    return store.change(run_id, **known)


def _age_s(since: float | None) -> float:
    return 0.0 if since is None else time.time() - since


def _look_up(store: RunStore, run: dict[str, Any]) -> dict[str, Any]:
    """Whether a submission without an answer became a job. Caller holds the store lock."""
    try:
        remote = hfjobs.find(run["id"], run["account"])
    except JobsError as exc:
        return store.change(run["id"], state="submission_unknown", check_error=str(exc))
    if remote:
        return _attach(store, run["id"], remote)
    seen = {"checked_at": now(), "check_error": None}
    age = _age_s(run["empty_unix"])
    if run["empty_unix"] is None or age > LOOKUP_GAP_S:
        seen.update(empty_lookups=run["empty_lookups"] + 1, empty_unix=time.time())
    elif age < 0:  # the clock was set back
        seen["empty_unix"] = time.time()
    if seen.get("empty_lookups", 0) < LOST_LOOKUPS:
        return store.change(run["id"], state="submission_unknown", **seen)
    message = "Hugging Face lists no job for this training: most likely it was not started"
    return _finish(store, run["id"], "failed", message=message, lost=True, **seen)


def needs_refresh(run: dict[str, Any]) -> bool:
    if run["job_id"] is None and run["state"] in FINISHED:
        return run["lost"] and _age_s(run["finished_unix"]) < SEARCH_FOR_S
    if run["state"] not in FINISHED or run["output_state"] == "pending":
        return True
    return _history_due(run)


def refresh(run_id: str, starting: bool = False) -> dict[str, Any]:
    """Ask Hugging Face about one run. A failed question changes nothing but ``check_error``.
    ``starting``: the caller holds the store lock."""
    store = RunStore()
    run = store.get(run_id)
    if not needs_refresh(run):
        return run
    if run["job_id"] is None:
        # held by another start: that one is still waiting for its answer
        with nullcontext(True) if starting else store.lock() as free:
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
        learned: dict[str, Any] = {}
        if remote.stage not in ("scheduling", *FINISHED):
            with suppress(JobsError):  # the state is known, and that is what costs money
                learned, _ = _read_log(run)
        run = _update(store, run_id, remote, **learned)
    if run["state"] in FINISHED and _history_due(run):
        run = _close_history(store, run)
    if run["state"] in FINISHED and run["output_state"] == "pending":
        run = _check_model(store, run)
    return run


def _own[Row: (trainmetrics.Point, trainmetrics.More)](
    run: dict[str, Any], points: list[Row]
) -> list[Row]:
    """Without points that this training cannot have printed, from a damaged file."""
    spec = run["spec"]
    first, last, every = spec["base_step"], spec["steps"], spec["log_freq"]
    return [p for p in points if first < p["step"] <= last and p["step"] % every == 0]


def _history(run: dict[str, Any]) -> list[trainmetrics.Point]:
    try:
        return _own(run, trainmetrics.MetricsStore().load(run["id"]))
    except OSError:
        return []


def _more_history(run: dict[str, Any]) -> list[trainmetrics.More]:
    try:
        return _own(run, trainmetrics.MetricsStore().load_more(run["id"]))
    except OSError:
        return []


def _history_due(run: dict[str, Any]) -> bool:
    """Whether the log of an ended training is still to be read: its history is not complete, or
    the file is gone or damaged."""
    if run["history_open"] or run["loss_step"] is None:
        return run["history_open"]
    return _age_s(run["finished_unix"]) < SEARCH_FOR_S and not _history(run)


def _whole_log_due(run: dict[str, Any]) -> bool:
    """The whole log may be many megabytes: not at every question."""
    asked = run["whole_unix"]
    if asked is None or (run["state"] in FINISHED and asked < (run["finished_unix"] or 0)):
        return True
    return not 0 <= _age_s(asked) < WHOLE_LOG_GAP_S


def _read_log(run: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """Keep the losses the log shows. Returns what the record says about them, and whether the
    history now holds everything that the log has."""
    spec, base = run["spec"], run["spec"]["base_step"]

    def losses(text: list[str]) -> list[trainmetrics.Point]:
        return trainmetrics.parse(
            text, steps=spec["steps"], base_step=base, log_freq=spec["log_freq"]
        )

    def extras(text: list[str]) -> list[trainmetrics.More]:
        return trainmetrics.parse_more(
            text, steps=spec["steps"], base_step=base, log_freq=spec["log_freq"]
        )

    def hole() -> bool:
        after = [p for p in known if p["step"] > read_to]
        return bool(after) and trainmetrics.has_gap(
            after, base_step=read_to, log_freq=spec["log_freq"]
        )

    known = _history(run)
    known_more = _more_history(run)
    read_to = run["read_to"] if known else base
    learned: dict[str, Any] = {}
    text = hfjobs.log_lines(run["job_id"], run["account"], LOG_LINES)
    known = trainmetrics.merge(known, losses(text))
    known_more = trainmetrics.merge_more(known_more, extras(text))
    complete = saved = False
    saved_more = True
    if run["state"] in FINISHED or (hole() and _whole_log_due(run)):
        learned["whole_unix"] = time.time()
        with suppress(JobsError):  # the newest lines are known all the same
            whole = hfjobs.log_lines(run["job_id"], run["account"])
            # an answer may be cut short without an error: then it lacks the newest lines
            complete = any(text) and set(text) <= set(whole)
            text = [*whole, *text]
            known = trainmetrics.merge(known, losses(whole))
            known_more = trainmetrics.merge_more(known_more, extras(whole))
    with suppress(OSError):  # a full disk must not hide how a paid job is doing
        known = _own(run, trainmetrics.MetricsStore().add(run["id"], known))
        saved = True
    if any(row[key] is not None for row in known_more for key in trainmetrics.MORE_KEYS):
        try:
            trainmetrics.MetricsStore().add_more(run["id"], known_more)
        except OSError:
            saved_more = False  # then the whole log is read again
    if saved and known and (complete or not hole()):
        read_to = known[-1]["step"]
    learned["read_to"] = read_to

    step = trainmetrics.last_step(text, steps=spec["steps"], base_step=base) or 0
    if known:  # a loss is printed before the bar is drawn again
        end = known[-1]
        step = max(step, end["step"])
        learned.update(loss=end["loss"], loss_step=end["step"])
        if step > (run["step"] or 0) or end["step"] > (run["loss_step"] or 0):
            left = trainmetrics.seconds_left(known, spec["steps"])
            if left and step > end["step"]:  # it went on since the last loss
                left *= (spec["steps"] - step) / (spec["steps"] - end["step"])
            learned.update(seconds_left=left, measured_unix=time.time())
    if step:
        learned["step"] = step
    return learned, complete and saved and saved_more


def _close_history(store: RunStore, run: dict[str, Any]) -> dict[str, Any]:
    """After the end, read the whole log: how long Hugging Face keeps it is not known."""
    if not _whole_log_due(run):
        return run
    try:
        learned, complete = _read_log(run)
    except JobsError:
        learned, complete = {}, False
    age = _age_s(run["finished_unix"])
    spec, known = run["spec"], _history(run)
    base, every = spec["base_step"], spec["log_freq"]
    whole = not known or not trainmetrics.has_gap(known, base_step=base, log_freq=every)
    if learned.get("loss_step", base) < spec["steps"] // every * every:
        # the last lines may come after the end; a training that was stopped has no more
        whole = whole and run["state"] != "done" and age > MODEL_WAIT_S
    # a line that cannot be read is missing for good
    done = complete and (whole or age > HISTORY_WAIT_S) or age > SEARCH_FOR_S
    return store.change(run["id"], **learned, history_open=not done)


def metrics(run_id: str, limit: int = 500) -> dict[str, Any]:
    """The losses and extra metrics of a run for a chart, ``spacing`` steps apart: at most
    ``limit``, and marks where a loss between them was not a number. ``bad``: how many of all were
    not. ``more`` aligns with ``points``; ``has`` lists the extra fields with at least one value.
    """
    run = RunStore().get(run_id)
    spec, known = run["spec"], _history(run)
    points, every = trainmetrics.thin(known, limit)
    spacing, bad = every * spec["log_freq"], sum(p["loss"] is None for p in known)
    first, steps = spec["base_step"], spec["steps"]
    by_step = {row["step"]: row for row in _more_history(run)}
    more = [by_step[p["step"]] for p in points if p["step"] in by_step]
    has = [key for key in trainmetrics.MORE_KEYS if any(row[key] is not None for row in more)]
    if not has:
        more = []
    return {
        "points": points,
        "spacing": spacing,
        "first": first,
        "steps": steps,
        "bad": bad,
        "more": more,
        "has": has,
    }


def _signed_in_as(account: str) -> bool:
    who = hub.account()
    return who["state"] == "signed_in" and who["user"].casefold() == account.casefold()


def _check_model(store: RunStore, run: dict[str, Any]) -> dict[str, Any]:
    """A job may end well and still leave no model behind: only the Hub can tell. ``missing`` is
    final, so it needs a repository that was read, or one that is not found by the account that
    owns it: to others the Hub hides it the same way. No answer or another refusal leaves it open.
    """
    late = _age_s(run["finished_unix"]) > MODEL_WAIT_S
    try:
        revision, names = hfjobs.model_files(run["spec"]["output"])
    except JobsError as exc:
        if isinstance(exc, NotFound) and late and _signed_in_as(run["account"]):
            return store.change(run["id"], output_state="missing", check_error=None)
        return store.change(run["id"], check_error=str(exc))
    found = training.latest_checkpoint(names)
    seen = {"checkpoint_step": found[1] if found and not found[2] else None, "check_error": None}
    if hfjobs.MODEL_FILES <= names:
        return store.change(run["id"], output_state="verified", output_revision=revision, **seen)
    if late:
        return store.change(run["id"], output_state="missing", **seen)
    return run


def _progress(run: dict[str, Any]) -> dict[str, Any]:
    """How long a run took and may still take, and about what it cost. None: not known."""
    clock, started = time.time(), run["started_unix"]
    shown: dict[str, Any] = {"elapsed_s": None, "left_s": None, "late": False, "cost": None}
    end = run["ended_unix"] if run["state"] in FINISHED else clock
    if started is not None and end is not None and end >= started:
        shown["elapsed_s"] = round(end - started)
        if run["price"] and run["max_usd"]:
            cost = min(
                Decimal(run["price"]) * math.ceil((end - started) / 60), Decimal(run["max_usd"])
            )
            shown["cost"] = str(cost.quantize(Decimal("0.01")))
    age = clock - (run["measured_unix"] or 0)
    if run["state"] == "running" and run["seconds_left"] is not None and 0 <= age < ESTIMATE_FOR_S:
        left = max(0.0, run["seconds_left"] - age)
        shown["left_s"] = round(left)
        if started is not None:
            shown["late"] = clock + left + ENDING_S > started + run["minutes"] * 60
    return shown


def public(run: dict[str, Any]) -> dict[str, Any]:
    """What the panel shows of a run."""
    keys = "id dataset account flavor minutes max_usd state message url step output_state"
    keys += " output_revision created_at checked_at check_error finished_at loss loss_step"
    keys += " read_to history_open imported checkpoint_step"
    spec = run["spec"]
    return {
        **{key: run.get(key) for key in keys.split()},
        **_progress(run),
        "loss_broken": run["loss_step"] is not None and run["loss"] is None,
        "open": needs_refresh(run),
        "steps": spec["steps"],
        "batch_size": spec.get("batch_size"),
        "dataset_repo": spec.get("dataset"),
        "revision": spec["revision"],
        "start": spec["start"],
        "parent_model": spec["parent"],
        "base_step": spec["base_step"],
        "output": spec["output"],
        "output_url": f"{hfjobs.HUB}/{spec['output']}",
    }


def model(run_id: str) -> dict[str, Any]:
    """What Hugging Face holds of the model of a run now: another training can start from it."""
    commit, names = hfjobs.model_files(RunStore().get(run_id)["spec"]["output"])
    found = training.latest_checkpoint(names)
    return {
        "id": run_id,
        "commit": commit,
        "finished": hfjobs.MODEL_FILES <= names,
        "checkpoint_step": found[1] if found and not found[2] else None,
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
