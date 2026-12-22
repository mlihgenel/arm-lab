"""Hugging Face Jobs, as much of it as a training needs.

Everything that differs between the two client versions arm-lab meets (0.35 beside LeRobot 0.4,
2.x beside 0.7) is here. A submission costs money and cannot be taken back by trying again, so
its outcomes are kept apart: a job, ``Rejected`` (certainly none) or ``NoAnswer`` (maybe one).
Client errors can quote credentials and signed links: their text never leaves this module.
"""

from __future__ import annotations

import inspect as signatures
import json
import re
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import quote

from armlab import hub
from armlab.dataset_revision import commit_id
from armlab.jobs import _readable, mask

HUB = "https://huggingface.co"
# Environment variables of a job: how a lost one is found again, and what it trains.
RUN_ID, RECIPE = "ARMLAB_RUN_ID", "ARMLAB_RECIPE"
SUBMIT_TIMEOUT_S = 60.0
LOG_QUIET_S = 5.0  # an old client's log stream that is silent this long has no more for now
LOG_TOTAL_S = 8.0  # and it is left after this, silent or not: a progress bar never is
JOB_ID = re.compile(r"[0-9a-f]{24}")
FLAVOR = re.compile(r"[a-z0-9][a-z0-9-]{0,40}")
STAGES = {
    "SCHEDULING": "scheduling",
    "RUNNING": "running",
    "UPDATING": "running",
    "COMPLETED": "done",
    "CANCELED": "cancelled",
    "ERROR": "failed",
    "DELETED": "failed",
}
MODEL_FILES = frozenset({"config.json", "model.safetensors", "train_config.json"})


class JobsError(RuntimeError):
    """Something about Hugging Face Jobs failed; the message is safe to show."""


class Rejected(JobsError):
    """Hugging Face refused: nothing was started or changed."""


class NotFound(Rejected):
    """It is not there, or this login may not see it: Hugging Face does not say which."""


class NoAnswer(JobsError):
    """No clear answer: what was asked for may or may not have happened."""


@dataclass(frozen=True)
class Flavor:
    name: str
    title: str
    gpu: str
    vram: str
    usd_per_minute: Decimal
    available: bool


@dataclass(frozen=True)
class RemoteJob:
    id: str
    url: str | None
    stage: str | None  # None: a stage this version does not know
    message: str | None
    started_unix: float | None = None
    finished_unix: float | None = None  # a cancelled job has none


@dataclass(frozen=True)
class Training:
    """A job that arm-lab started, on whatever computer. What it says is not checked yet."""

    job: RemoteJob
    run_id: str
    recipe: str
    flavor: str
    minutes: int | None
    created_unix: float | None


def _refusal(status: int) -> Rejected:
    reasons = {
        401: "the Hugging Face login has no permission for this (it needs to write and run Jobs)",
        402: f"not enough credit on the Hugging Face account: {HUB}/settings/billing",
        404: "Hugging Face does not have it, or this login may not see it",
        429: "Hugging Face asks to wait: too many requests",
    }
    reasons[403] = reasons[401]
    kind = NotFound if status == 404 else Rejected
    return kind(reasons.get(status, f"Hugging Face refused the request (HTTP {status})"))


def _ask(call: Callable[[], Any], timeout: float | None = None) -> Any:
    try:
        return hub._within(call, timeout)
    except Exception as exc:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        if isinstance(status, int) and 400 <= status < 500 and status != 408:
            raise _refusal(status) from None
        raise NoAnswer(f"no clear answer from Hugging Face ({type(exc).__name__})") from None


def check_client() -> None:
    """Whether a paid job can be sent from this process without giving the login away."""
    try:
        from huggingface_hub import constants
    except ImportError:
        raise Rejected("huggingface_hub is not installed") from None
    if constants.HF_DEBUG:  # both clients print the body of a request, secrets included
        raise Rejected("HF_DEBUG is on and would print the login: start arm-lab without it")
    if constants.ENDPOINT.rstrip("/") != HUB:
        raise Rejected(f"training works only with {HUB}: start arm-lab without HF_ENDPOINT")


def _api() -> Any:
    try:
        from huggingface_hub import HfApi, get_token
    except ImportError:
        raise Rejected("huggingface_hub is not installed") from None
    if not get_token():
        raise Rejected(f"not logged in: {hub.LOGIN_HINT}")
    return HfApi()


def hardware() -> list[Flavor]:
    """Machines with one GPU and their price now. Asked over HTTP: the 0.35 client cannot."""
    try:
        from huggingface_hub.utils import get_session
    except ImportError:
        raise Rejected("huggingface_hub is not installed") from None

    def ask() -> Any:
        response = get_session().get(f"{HUB}/api/jobs/hardware", timeout=hub.HUB_TIMEOUT_S)
        response.raise_for_status()
        return response.json()

    try:
        rows = _ask(ask)
    except JobsError:
        rows = None
    if not isinstance(rows, list):
        raise NoAnswer("could not read the price list of Hugging Face Jobs")
    return [flavor for row in rows if (flavor := _flavor(row))]


def _flavor(row: Any) -> Flavor | None:
    if not isinstance(row, dict):
        return None
    name, gpu, price = row.get("name"), row.get("accelerator"), row.get("unitCostMicroUSD")
    if (
        not isinstance(name, str)
        or not FLAVOR.fullmatch(name)
        or not isinstance(gpu, dict)
        or gpu.get("type") != "gpu"
        or str(gpu.get("quantity")) != "1"
        or type(price) is not int
        or price <= 0
        or row.get("unitLabel") != "minute"
    ):
        return None
    return Flavor(
        name=name,
        title=str(row.get("prettyName") or name),
        gpu=str(gpu.get("model") or ""),
        vram=str(gpu.get("vram") or ""),
        usd_per_minute=Decimal(price) / 1_000_000,
        available=row.get("availability") != "unavailable",
    )


def _submitted(info: Any) -> RemoteJob:
    """The client's own description of the job it just sent."""
    job_id = getattr(info, "id", None)
    if not isinstance(job_id, str) or not JOB_ID.fullmatch(job_id):
        raise NoAnswer("Hugging Face answered without a job ID")
    url = getattr(info, "url", None)
    status = getattr(info, "status", None)
    stage = getattr(status, "stage", None)
    page = re.fullmatch(rf"{re.escape(HUB)}/jobs/[A-Za-z0-9._-]+/{job_id}", str(url))
    return RemoteJob(
        id=job_id,
        url=url if page else None,
        stage=STAGES.get(str(getattr(stage, "value", stage))),
        message=_message(getattr(status, "message", None)),
    )


def _described(row: Any, namespace: str) -> RemoteJob:
    """A job as the service describes it. Not through the client: 0.35 leaves the times out."""
    job_id = row.get("id") if isinstance(row, dict) else None
    if not isinstance(job_id, str) or not JOB_ID.fullmatch(job_id):
        raise NoAnswer("Hugging Face answered without a job")
    owner = row.get("owner")
    name = owner.get("name") if isinstance(owner, dict) else None
    if isinstance(name, str) and name.casefold() != namespace.casefold():
        raise NoAnswer("Hugging Face answered about a job of another account")
    status = row.get("status")
    status = status if isinstance(status, dict) else {}
    return RemoteJob(
        id=job_id,
        url=f"{HUB}/jobs/{quote(namespace, safe='')}/{job_id}",
        stage=STAGES.get(str(status.get("stage"))),
        message=_message(status.get("message")),
        started_unix=_unix(row.get("startedAt")),
        finished_unix=_unix(row.get("finishedAt")),
    )


def _message(text: Any) -> str | None:
    return mask(str(text))[:300] if text else None


def _unix(text: Any) -> float | None:
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except (AttributeError, ValueError, OverflowError, OSError):
        return None


def submit(
    *,
    run_id: str,
    image: str,
    command: list[str],
    flavor: str,
    minutes: int,
    namespace: str,
    recipe: str,
) -> RemoteJob:
    """Start one paid job. Asks exactly once, whatever happens."""
    check_client()
    api = _api()
    from huggingface_hub import get_token

    token = get_token()

    def ask() -> Any:
        return api.run_job(
            image=image,
            command=command,
            env={RUN_ID: run_id, RECIPE: recipe},
            secrets={"HF_TOKEN": token},
            token=token,
            flavor=flavor,
            timeout=minutes * 60,
            namespace=namespace,
        )

    return _submitted(_ask(ask, SUBMIT_TIMEOUT_S))


def inspect(job_id: str, namespace: str) -> RemoteJob:
    _api()  # a login is needed
    from huggingface_hub.utils import build_hf_headers, get_session

    def ask() -> Any:
        response = get_session().get(
            f"{_jobs(namespace)}/{job_id}", headers=build_hf_headers(), timeout=hub.HUB_TIMEOUT_S
        )
        response.raise_for_status()
        return response.json()

    remote = _described(_ask(ask), namespace)
    if remote.id != job_id:
        raise NoAnswer("Hugging Face answered about another job")
    return remote


def find(run_id: str, namespace: str) -> RemoteJob | None:
    """The job that carries this run ID; None when Hugging Face answers and lists none."""
    for row in _all_jobs(namespace):
        environment = row.get("environment") or {}
        if not isinstance(environment, dict):  # it may be the one that is looked for
            raise NoAnswer("Hugging Face answered with a job that cannot be read")
        if environment.get(RUN_ID) == run_id:
            return _described(row, namespace)
    return None


def trainings(namespace: str) -> list[Training]:
    """The jobs that carry the recipe of a training, newest first as the service lists them."""
    found = []
    for row in _all_jobs(namespace):
        environment = row.get("environment")
        environment = environment if isinstance(environment, dict) else {}
        run_id, recipe = environment.get(RUN_ID), environment.get(RECIPE)
        if not isinstance(run_id, str) or not isinstance(recipe, str):
            continue
        flavor, seconds = row.get("flavor"), row.get("timeout")
        try:
            job = _described(row, namespace)
        except NoAnswer:  # one odd row must not hide the others
            job = RemoteJob("", None, None, None)
        found.append(
            Training(
                job=job,
                run_id=run_id,
                recipe=recipe,
                flavor=flavor if isinstance(flavor, str) and FLAVOR.fullmatch(flavor) else "",
                minutes=seconds // 60 if type(seconds) is int and seconds >= 60 else None,
                created_unix=_unix(row.get("createdAt")),
            )
        )
    return found


def _jobs(namespace: str) -> str:
    return f"{HUB}/api/jobs/{quote(namespace, safe='')}"


def _all_jobs(namespace: str) -> list[dict[str, Any]]:
    """On every page: `list_jobs` of the 0.35 client reads only the first."""
    _api()
    from huggingface_hub.utils import build_hf_headers
    from huggingface_hub.utils._pagination import paginate

    rows = _ask(lambda: list(paginate(_jobs(namespace), params={}, headers=build_hf_headers())))
    if not all(isinstance(row, dict) for row in rows):
        raise NoAnswer("Hugging Face answered without a list of jobs")
    return rows


def cancel(job_id: str, namespace: str) -> None:
    api = _api()
    _ask(lambda: api.cancel_job(job_id=job_id, namespace=namespace))


def log_tail(job_id: str, namespace: str, lines: int) -> str:
    """The last lines a job printed so far, to be shown."""
    text = "\n".join(log_lines(job_id, namespace, lines))
    return mask("\n".join(_readable(text)[-lines:]))


def log_lines(job_id: str, namespace: str, lines: int | None = None) -> list[str]:
    """What a job printed so far (its last lines, or all), without waiting for more. As it was
    printed: with the overwritten progress bars, and with whatever secret is in it."""
    api = _api()
    if _follows_only(api):
        return _ask(lambda: _stream(job_id, namespace, lines))
    ask = {"job_id": job_id, "namespace": namespace, "follow": False, "tail": lines}
    return _ask(lambda: list(api.fetch_job_logs(**ask)))


def _follows_only(api: Any) -> bool:
    """The 0.35 client: its log never ends before the job."""
    return "follow" not in signatures.signature(api.fetch_job_logs).parameters


def _stream(job_id: str, namespace: str, lines: int | None) -> list[str]:
    """The 0.35 client follows a log until the job ends, hours later: read the stream here, and
    stop when it goes quiet."""
    from huggingface_hub.utils import build_hf_headers, get_session

    found: deque[str] = deque(maxlen=lines)
    until = time.monotonic() + LOG_TOTAL_S
    response = get_session().get(
        f"{_jobs(namespace)}/{job_id}/logs",
        params={} if lines is None else {"tail": lines},
        headers=build_hf_headers(),
        stream=True,
        timeout=LOG_QUIET_S,
    )
    try:
        response.raise_for_status()
        try:
            rest = b""
            for piece in response.iter_content(1024):  # not by line: one may never end
                *whole, rest = (rest + piece).split(b"\n")
                found.extend(text for raw in whole if (text := _log_text(raw)) is not None)
                if time.monotonic() > until:
                    break
        except Exception:  # noqa: BLE001 - quiet (a read timeout) or cut: what came is the answer
            pass
    finally:
        response.close()
    return list(found)


def _log_text(raw: bytes) -> str | None:
    if not raw.startswith(b"data: {"):
        return None
    try:
        text = str(json.loads(raw[len(b"data: ") :]).get("data", ""))
    except ValueError:
        return None
    return None if text.startswith("===== Job started") else text


def dataset_info(repo_id: str, revision: str) -> dict[str, Any]:
    """``meta/info.json`` of the data at exactly this commit."""
    return _json(repo_id, revision, "dataset", "meta/info.json")


def model_json(repo_id: str, revision: str, name: str) -> dict[str, Any]:
    """A JSON file of a model at exactly this commit."""
    return _json(repo_id, revision, "model", name)


def _json(repo_id: str, revision: str, kind: str, name: str) -> dict[str, Any]:
    api = _api()
    from huggingface_hub import hf_hub_download

    # The download alone may answer from the cache, for data that is gone or not ours to read.
    _ask(lambda: api.repo_info(repo_id, revision=revision, repo_type=kind))
    file = _ask(lambda: hf_hub_download(repo_id, name, repo_type=kind, revision=revision))
    try:
        info = json.loads(Path(file).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise Rejected(f"the {kind}'s {name} cannot be read") from None
    return info if isinstance(info, dict) else {}


def create_model(repo_id: str) -> None:
    """A new private repository. Also shows, before anything is paid for, that this login may
    write: a job that cannot save its model is money lost."""
    api = _api()
    _ask(lambda: api.create_repo(repo_id, repo_type="model", private=True, exist_ok=False))


def model_files(repo_id: str, revision: str | None = None) -> tuple[str, frozenset[str]]:
    """The newest commit of a model (or this one) and its files. Finished: all of
    ``MODEL_FILES`` are there."""
    api = _api()
    info = _ask(lambda: api.repo_info(repo_id, revision=revision, repo_type="model"))
    files, commit = getattr(info, "siblings", None), commit_id(getattr(info, "sha", None))
    if files is None or commit is None:  # says nothing about what is there
        raise NoAnswer("Hugging Face answered without the files of the model")
    names = (getattr(item, "rfilename", None) for item in files)
    return commit, frozenset(name for name in names if isinstance(name, str))


def file_sizes(repo_id: str, revision: str, kind: str) -> dict[str, tuple[int, str | None]]:
    """Size of every file of a model or dataset at exactly this commit, and the SHA-256 of the
    large ones (Hugging Face gives none for small files)."""
    api = _api()
    info = _ask(
        lambda: api.repo_info(repo_id, revision=revision, repo_type=kind, files_metadata=True)
    )
    if commit_id(getattr(info, "sha", None)) != revision or not info.siblings:
        raise NoAnswer(f"Hugging Face answered without the files of the {kind}")
    found = {}
    for item in info.siblings:
        if type(item.size) is not int:
            raise NoAnswer(f"Hugging Face did not say how large the files of the {kind} are")
        lfs = item.lfs
        digest = lfs.get("sha256") if isinstance(lfs, dict) else getattr(lfs, "sha256", None)
        found[item.rfilename] = (item.size, digest)
    return found
