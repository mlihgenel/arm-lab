"""Upload a dataset to the Hugging Face Hub.

arm-lab never asks for, receives or stores a token: ``huggingface_hub`` reads the one saved on
this computer by ``hf auth login``, by the panel's sign-in with a code (``hublogin``) or in
``HF_TOKEN``. The agent may sit behind a tunnel, so the panel must not collect secrets.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import socket
import threading
from collections.abc import Callable
from concurrent.futures import Future
from datetime import datetime
from pathlib import Path
from typing import Any

from armlab import oscompat
from armlab.dataset_revision import (
    cached_manifest,
    commit_id,
    content_digest,
    history_file,
    transfer_history,
    writable_sidecar,
)
from armlab.datasets_tools import validate
from armlab.jobs import lock_dataset
from armlab.recording import quiet_torchcodec, read_sidecar, update_sidecar
from armlab.transfer_files import (
    require_approval,
    stage_dataset,
    transfer_plan,
)

REPO_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,95}/[A-Za-z0-9][A-Za-z0-9._-]{0,95}$")
DEFAULT_TAGS = ["LeRobot", "so101", "armlab"]
HUB_TIMEOUT_S = 20.0  # one question to the Hub
LOGIN_HINT = "sign in under Settings, Hugging Face, or run `hf auth login` on the robot computer"
DATASET_URL_PREFIX = "https://huggingface.co/datasets/"


def dataset_url(value: Any) -> str | None:
    if not isinstance(value, str) or not value.startswith(DATASET_URL_PREFIX):
        return None
    repo = value.removeprefix(DATASET_URL_PREFIX)
    if ".." in repo or not REPO_ID.fullmatch(repo):
        return None
    return value


def account() -> dict[str, Any]:
    """Only public identity fields leave the Hub client."""
    result = dict(
        user=None,
        orgs=[],
        computer=socket.gethostname(),
        token_source=None,
        checked_at=datetime.now().isoformat(timespec="seconds"),
        reason=None,
    )
    try:
        from huggingface_hub import HfApi, get_token
    except ImportError:
        return dict(result, state="not_installed", reason="huggingface_hub is not installed")
    try:
        if not get_token():
            return dict(result, state="no_login", reason=f"not logged in: {LOGIN_HINT}")
        result["token_source"] = (
            "environment"
            if any(os.getenv(k, "").strip() for k in ("HF_TOKEN", "HUGGING_FACE_HUB_TOKEN"))
            else "saved"
        )
        me = _within(HfApi().whoami)
        user = me.get("name")
        if not user:
            return dict(result, state="denied", reason="Hugging Face access denied")
        return dict(
            result, state="signed_in", user=user, orgs=[o["name"] for o in me.get("orgs", [])]
        )
    except Exception as exc:
        if getattr(getattr(exc, "response", None), "status_code", None) in (401, 403):
            return dict(result, state="denied", reason="Hugging Face access denied")
        return dict(result, state="unreachable", reason="Could not reach Hugging Face")


def _within(call: Callable[[], Any], timeout: float | None = None) -> Any:
    """``call()``, given up after ``HUB_TIMEOUT_S`` (or ``timeout``): the Hub client may wait
    forever on a connection that went silent, while the caller holds the dataset. An abandoned
    call may still finish: only for calls that change nothing, or whose effect is looked up
    afterwards."""
    future: Future = Future()

    def work() -> None:
        try:
            future.set_result(call())
        except BaseException as exc:
            future.set_exception(exc)

    threading.Thread(target=work, name="hub-request", daemon=True).start()
    return future.result(HUB_TIMEOUT_S if timeout is None else timeout)


def identity() -> dict[str, Any]:
    who = account()
    if who["user"]:
        return {"user": who["user"], "orgs": who["orgs"]}
    return {"user": None, "reason": who["reason"]}


def check_request(repo_id: Any, private: Any, license_: Any) -> tuple[str, bool, str]:
    if not isinstance(repo_id, str) or not REPO_ID.fullmatch(repo_id) or ".." in repo_id:
        raise ValueError("repo id must look like user-or-organisation/name")
    if not isinstance(private, bool):
        raise ValueError("private must be true or false")
    if not isinstance(license_, str) or not re.fullmatch(r"[a-z0-9.-]{1,40}", license_):
        raise ValueError("license must be an identifier such as apache-2.0")
    return repo_id, private, license_


def ready_dataset(path: Path) -> None:
    """Raise unless the dataset may be sent: not an unfinished recording, and consistent.

    Datasets without a recording status (older versions, other tools) are judged by the check
    alone. Nothing is written: the dataset may be in a read-only folder.
    """
    if read_sidecar(path).get("recording_status") in ("in_progress", "incomplete"):
        raise RuntimeError("the dataset was not completed: run `armlab dataset repair` first")
    report = validate(path, save=False)
    if not report.ok:
        raise RuntimeError(f"the dataset failed its check: {report.problems[0]}")


def save_transfer_sidecar(ctx, path: Path, change) -> None:
    history = transfer_history(path)
    change(history)
    fallback = history_file(path)
    if writable_sidecar(path):
        try:
            update_sidecar(path, lambda side: side.update(history))
            if fallback.exists():
                oscompat.atomic_write_text(fallback, "{}")
            return
        except OSError as exc:
            if ctx is not None:
                ctx.log(f"warning: could not update the local transfer history: {exc}")
    oscompat.atomic_write_text(fallback, json.dumps(history))


def verify_remote(api, repo_id, revision, entries) -> list[str]:
    pending = {e["path"]: e for e in entries}
    problems = []
    for item in api.list_repo_tree(repo_id, repo_type="dataset", revision=revision, recursive=True):
        if not hasattr(item, "size") or not item.path.startswith(("meta/", "data/", "videos/")):
            continue
        entry = pending.pop(item.path, None)
        lfs = getattr(item, "lfs", None)
        sha = lfs.get("sha256") if isinstance(lfs, dict) else getattr(lfs, "sha256", None)
        if entry is None or item.size != entry["bytes"] or (sha and sha != entry["sha256"]):
            problems.append(item.path)
    return problems + sorted(pending)


def remote_status(path: Path, *, api=None) -> dict:
    """Check the expected branch head on demand, keeping the data commit separate."""
    with lock_dataset(path):
        return _check_upload(path, api)


def _check_upload(path, api):
    record = transfer_history(path).get("hub")
    check = _remote_check(record, api)
    if isinstance(record, dict):
        with contextlib.suppress(OSError):
            save_transfer_sidecar(None, path, lambda side: side["hub"].update(last_check=check))
    return check


def _remote_check(record, api):

    def result(state, detail):
        return dict(
            state=state, checked_at=datetime.now().isoformat(timespec="seconds"), detail=detail
        )

    if (
        not isinstance(record, dict)
        or not record.get("revision")
        or record.get("verified") is not True
    ):
        return result("unverified", "No verified upload")
    repo = record.get("repo_id")
    if not isinstance(repo, str) or not REPO_ID.fullmatch(repo) or ".." in repo:
        return result("unverified", "Invalid repository")
    try:
        if api is None:
            from huggingface_hub import HfApi, get_token

            if not get_token():
                return result("no_login", LOGIN_HINT)
            api = HfApi()
        if not _within(api.whoami).get("name"):
            return result("no_login", LOGIN_HINT)
        info = _within(lambda: api.repo_info(repo, repo_type="dataset"))
        if info.sha != record.get("head", record["revision"]) or info.private != record.get(
            "private"
        ):
            return result("hub_differs", "Revision or visibility changed")
    except Exception as exc:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        if status == 401 or type(exc).__name__ == "LocalTokenNotFoundError":
            return result("no_login", LOGIN_HINT)
        if (
            status == 404
            or isinstance(exc, FileNotFoundError)
            or type(exc).__name__ == "RepositoryNotFoundError"
        ):
            return result("hub_differs", "Repository unavailable")
        return result("unreachable", "Could not check the Hub")
    return result("hub_verified", "Revision and visibility match")


@contextlib.contextmanager
def _hub_errors():
    # Client exception strings can contain credentials or signed URLs.
    try:
        yield
    except Exception as exc:
        raise RuntimeError(f"Hub request failed ({type(exc).__name__})") from None


def _inspect(api, repo_id: str, private: bool, entries) -> tuple[Any, dict]:
    from huggingface_hub.errors import RepositoryNotFoundError

    with _hub_errors():
        try:
            existing = _within(lambda: api.repo_info(repo_id, repo_type="dataset"))
        except RepositoryNotFoundError:
            existing = None
    revision = None
    current = {}
    if existing is not None:
        if private and not existing.private:
            raise RuntimeError(f"{repo_id} exists and is public; choose another name")
        revision = existing.sha
        with _hub_errors():
            names = _within(
                lambda: list(api.list_repo_files(repo_id, repo_type="dataset", revision=revision))
            )
            current = {n: None for n in names if n.startswith(("meta/", "data/", "videos/"))}
    is_private = private if existing is None else existing.private
    visibility = "private" if is_private else "public"
    destination = f"{DATASET_URL_PREFIX}{repo_id} ({visibility})"
    files = {e["path"]: e["bytes"] for e in entries}
    with _hub_errors():
        user = _within(api.whoami).get("name")
    if not user:
        raise RuntimeError(LOGIN_HINT)
    plan = transfer_plan(
        destination,
        files,
        current,
        revision=revision,
        fingerprints={"account": user, "digest": content_digest(entries), "private": str(private)},
    )
    plan.update(account=user, visibility=visibility)
    return existing, plan


def card_license(path: Path, requested: str, *, explicit=False) -> str | None:
    if explicit:
        return requested
    side = read_sidecar(path)
    own = not isinstance(side.get("imported"), dict)
    added = added_licenses(side)
    if not added:
        return requested
    values = {*added, requested} if own and len(added) < len(_merged(side)) else set(added)
    value = values.pop() if len(values) == 1 else None
    return value if isinstance(value, str) and re.fullmatch(r"[a-z0-9.-]{1,40}", value) else None


def _merged(side: dict) -> list[dict]:
    merged = side.get("merged")
    sources = merged.get("sources") if isinstance(merged, dict) else None
    return [s for s in sources if isinstance(s, dict)] if isinstance(sources, list) else []


def added_licenses(side: dict) -> list[str | None]:
    """The license (None: unknown) of the dataset if it was added from elsewhere, or of every
    added one that was merged into it. Empty: all of it was recorded by this user."""
    if isinstance(side.get("imported"), dict):
        found = [side["imported"]]
    else:
        found = [s["imported"] for s in _merged(side) if isinstance(s.get("imported"), dict)]
    return [f.get("license") if isinstance(f.get("license"), str) else None for f in found]


def preview(params: dict) -> dict:
    from huggingface_hub import HfApi

    repo_id, private, _ = check_request(
        params["repo_id"], params.get("private", True), params.get("license", "apache-2.0")
    )
    path = Path(params["path"])
    with lock_dataset(path):
        entries = cached_manifest(path)
        ready_dataset(path)
        api = HfApi()
        plan = _inspect(api, repo_id, private, entries)[1]
        if not private and added_licenses(read_sidecar(path)):
            plan.setdefault("warnings", []).append("Share it only if its owner allows it.")
        previous = transfer_history(path).get("hub")
        if isinstance(previous, dict) and previous.get("repo_id") == repo_id:
            plan["remote_status"] = _check_upload(path, api)
        return plan


def run(params: dict, ctx) -> dict:
    """The ``hub_push`` job."""
    from huggingface_hub import HfApi
    from huggingface_hub.errors import RevisionNotFoundError
    from lerobot.datasets.lerobot_dataset import (
        CODEBASE_VERSION,
        LeRobotDataset,
        create_lerobot_dataset_card,
    )

    path = Path(params["path"])
    repo_id, private, license_ = check_request(
        params["repo_id"], params.get("private", True), params.get("license", "apache-2.0")
    )
    ctx.progress(None, "checking")
    with stage_dataset(path, getattr(ctx, "transfer_path", None)) as (staged, files):
        ready_dataset(staged)
        api = HfApi()
        entries = cached_manifest(path, staged=staged)
        existing, plan = _inspect(api, repo_id, private, entries)
        require_approval(plan, params.get("approval"))
        ctx.progress(None, "uploading")
        ctx.log(f"uploading to {repo_id} ({'private' if private else 'PUBLIC'})")
        quiet_torchcodec()  # `armlab send --hub` runs this in the terminal, not in a job
        dataset = LeRobotDataset(f"local/{path.name}", root=staged)
        card = create_lerobot_dataset_card(
            tags=list(dict.fromkeys(DEFAULT_TAGS + list(params.get("tags") or []))),
            dataset_info=dataset.meta.info,
            license=card_license(path, license_, explicit="license" in params),
            repo_id=repo_id,
        )
        with _hub_errors():
            if existing is None:
                api.create_repo(repo_id, private=private, repo_type="dataset", exist_ok=False)
            commit = api.upload_folder(
                repo_id=repo_id,
                folder_path=staged,
                repo_type="dataset",
                allow_patterns=list(files),
                parent_commit=existing.sha if existing is not None else None,
                delete_patterns=plan["remove"] or None,
            )
            oid = commit.oid
        if not commit_id(oid):
            raise RuntimeError("Missing Hub commit ID")
        ctx.progress(None, "verifying")
        with _hub_errors():
            problems = verify_remote(api, repo_id, oid, entries)
        if problems:
            raise RuntimeError(f"Hub verification failed for {len(problems)} file(s)")
    with _hub_errors():
        card_commit = card.push_to_hub(repo_id=repo_id, repo_type="dataset", parent_commit=oid)
        with contextlib.suppress(RevisionNotFoundError):
            api.delete_tag(repo_id, tag=CODEBASE_VERSION, repo_type="dataset")
        api.create_tag(repo_id, tag=CODEBASE_VERSION, repo_type="dataset")
    head = commit_id(getattr(card_commit, "oid", None)) or oid
    url = f"{DATASET_URL_PREFIX}{repo_id}"
    save_transfer_sidecar(
        ctx,
        path,
        lambda side: side.update(
            hub={
                "repo_id": repo_id,
                "private": existing.private if existing is not None else private,
                "revision": oid,
                "head": head,
                "digest": content_digest(entries),
                "files": len(entries),
                "verified": True,
                "url": url,
                "pushed_at": datetime.now().isoformat(timespec="seconds"),
                "episodes": read_sidecar(path).get("episodes_saved"),
            }
        ),
    )
    return {"repo_id": repo_id, "url": url, "revision": oid, "verified": True}
