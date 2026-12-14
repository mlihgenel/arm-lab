"""Upload a dataset to the Hugging Face Hub.

arm-lab never asks for, receives or stores a token: ``huggingface_hub`` reads the one saved on
this computer by ``hf auth login`` (or ``HF_TOKEN``). The agent may sit behind a tunnel, so the
panel must not collect secrets.
"""

from __future__ import annotations

import contextlib
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from armlab.datasets_tools import validate
from armlab.recording import read_sidecar, update_sidecar
from armlab.transfer_files import (
    dataset_files,
    require_approval,
    stage_dataset,
    transfer_plan,
)

REPO_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,95}/[A-Za-z0-9][A-Za-z0-9._-]{0,95}$")
DEFAULT_TAGS = ["LeRobot", "so101", "armlab"]
LOGIN_HINT = "run `hf auth login` (or `huggingface-cli login`) on the robot computer"
DATASET_URL_PREFIX = "https://huggingface.co/datasets/"


def dataset_url(value: Any) -> str | None:
    if not isinstance(value, str) or not value.startswith(DATASET_URL_PREFIX):
        return None
    repo = value.removeprefix(DATASET_URL_PREFIX)
    if ".." in repo or not REPO_ID.fullmatch(repo):
        return None
    return value


def identity() -> dict[str, Any]:
    """Who this computer is logged in as: ``{user, orgs}``, or ``{user: None, reason}``."""
    try:
        from huggingface_hub import HfApi, get_token
    except ImportError:
        return {"user": None, "reason": "huggingface_hub is not installed (it comes with LeRobot)"}
    if not get_token():
        return {"user": None, "reason": f"not logged in: {LOGIN_HINT}"}
    try:
        me = HfApi().whoami()
    except Exception as exc:  # noqa: BLE001 - network or an expired token
        return {"user": None, "reason": f"could not reach Hugging Face: {type(exc).__name__}"}
    return {"user": me.get("name"), "orgs": [o["name"] for o in me.get("orgs", [])]}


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
    try:
        update_sidecar(path, change)
    except OSError as exc:
        ctx.log(f"warning: could not update the local transfer history: {exc}")


def _inspect(api, repo_id: str, private: bool, files: dict[str, int]) -> tuple[Any, dict]:
    from huggingface_hub.errors import RepositoryNotFoundError

    try:
        existing = api.repo_info(repo_id, repo_type="dataset")
    except RepositoryNotFoundError:
        existing = None
    revision = None
    current = {}
    if existing is not None:
        if private and not existing.private:
            raise RuntimeError(f"{repo_id} exists and is public; choose another name")
        revision = existing.sha
        current = {
            name: None
            for name in api.list_repo_files(repo_id, repo_type="dataset", revision=revision)
            if name.startswith(("meta/", "data/", "videos/"))
        }
    is_private = private if existing is None else existing.private
    visibility = "private" if is_private else "public"
    destination = f"{DATASET_URL_PREFIX}{repo_id} ({visibility})"
    return existing, transfer_plan(destination, files, current, revision=revision)


def preview(params: dict) -> dict:
    from huggingface_hub import HfApi

    repo_id, private, _ = check_request(
        params["repo_id"], params.get("private", True), params.get("license", "apache-2.0")
    )
    path = Path(params["path"])
    files = dataset_files(path)
    ready_dataset(path)  # read-only check; the job checks its staged copy again
    return _inspect(HfApi(), repo_id, private, files)[1]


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
        existing, plan = _inspect(api, repo_id, private, files)
        require_approval(plan, params.get("approval"))
        ctx.progress(None, "uploading")
        ctx.log(f"uploading to {repo_id} ({'private' if private else 'PUBLIC'})")
        dataset = LeRobotDataset(f"local/{path.name}", root=staged)
        card = create_lerobot_dataset_card(
            tags=list(dict.fromkeys(DEFAULT_TAGS + list(params.get("tags") or []))),
            dataset_info=dataset.meta.info,
            license=license_,
            repo_id=repo_id,
        )
        if existing is None:
            api.create_repo(repo_id, private=private, repo_type="dataset", exist_ok=False)
        api.upload_folder(
            repo_id=repo_id,
            folder_path=staged,
            repo_type="dataset",
            allow_patterns=list(files),
            parent_commit=existing.sha if existing is not None else None,
            delete_patterns=plan["remove"] or None,
        )
    card.push_to_hub(repo_id=repo_id, repo_type="dataset")
    with contextlib.suppress(RevisionNotFoundError):
        api.delete_tag(repo_id, tag=CODEBASE_VERSION, repo_type="dataset")
    api.create_tag(repo_id, tag=CODEBASE_VERSION, repo_type="dataset")
    url = f"{DATASET_URL_PREFIX}{repo_id}"
    save_transfer_sidecar(
        ctx,
        path,
        lambda side: side.update(
            hub={
                "repo_id": repo_id,
                "private": private,
                "url": url,
                "pushed_at": datetime.now().isoformat(timespec="seconds"),
                "episodes": side.get("episodes_saved"),
            }
        ),
    )
    return {"repo_id": repo_id, "url": url}
