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
from decimal import Decimal
from pathlib import Path
from typing import Any

from armlab import hub
from armlab.dataset_revision import commit_id
from armlab.jobs import _readable, mask

HUB = "https://huggingface.co"
RUN_ID = "ARMLAB_RUN_ID"  # an environment variable of the job: how a lost one is found again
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
MODEL_FILES = {"config.json", "model.safetensors", "train_config.json"}


class JobsError(RuntimeError):
    """Something about Hugging Face Jobs failed; the message is safe to show."""


class Rejected(JobsError):
    """Hugging Face refused: nothing was started or changed."""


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


def _refusal(status: int) -> Rejected:
    reasons = {
        401: "the Hugging Face login has no permission for this (it needs to write and run Jobs)",
        402: f"not enough credit on the Hugging Face account: {HUB}/settings/billing",
        404: "Hugging Face does not have it, or this login may not see it",
        429: "Hugging Face asks to wait: too many requests",
    }
    reasons[403] = reasons[401]
    return Rejected(reasons.get(status, f"Hugging Face refused the request (HTTP {status})"))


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


def _remote(info: Any) -> RemoteJob:
    job_id = getattr(info, "id", None)
    if not isinstance(job_id, str) or not JOB_ID.fullmatch(job_id):
        raise NoAnswer("Hugging Face answered without a job ID")
    url = getattr(info, "url", None)
    status = getattr(info, "status", None)
    stage = getattr(status, "stage", None)
    message = getattr(status, "message", None)
    page = re.fullmatch(rf"{re.escape(HUB)}/jobs/[A-Za-z0-9._-]+/{job_id}", str(url))
    return RemoteJob(
        id=job_id,
        url=url if page else None,
        stage=STAGES.get(str(getattr(stage, "value", stage))),
        message=mask(str(message))[:300] if message else None,
    )


def submit(
    *, run_id: str, image: str, command: list[str], flavor: str, minutes: int, namespace: str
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
            env={RUN_ID: run_id},
            secrets={"HF_TOKEN": token},
            token=token,
            flavor=flavor,
            timeout=minutes * 60,
            namespace=namespace,
        )

    return _remote(_ask(ask, SUBMIT_TIMEOUT_S))


def inspect(job_id: str, namespace: str) -> RemoteJob:
    api = _api()
    return _remote(_ask(lambda: api.inspect_job(job_id=job_id, namespace=namespace)))


def find(run_id: str, namespace: str) -> RemoteJob | None:
    """The job that carries this run ID; None when Hugging Face answers and lists none."""
    api = _api()
    if not _follows_only(api):
        jobs = _ask(lambda: list(api.list_jobs(namespace=namespace)))
    else:
        rows = _ask(lambda: _all_jobs(namespace))
        if not all(isinstance(row, dict) for row in rows):
            raise NoAnswer("Hugging Face answered without a list of jobs")
        for row in rows:
            if (row.get("environment") or {}).get(RUN_ID) == run_id:
                return inspect(str(row.get("id")), namespace)
        return None
    for info in jobs:
        if (getattr(info, "environment", None) or {}).get(RUN_ID) == run_id:
            return _remote(info)
    return None


def _follows_only(api: Any) -> bool:
    """The 0.35 client: its log never ends before the job, and its job list is one page."""
    return "follow" not in signatures.signature(api.fetch_job_logs).parameters


def _all_jobs(namespace: str) -> list[Any]:
    from huggingface_hub.utils import build_hf_headers
    from huggingface_hub.utils._pagination import paginate

    return list(paginate(f"{HUB}/api/jobs/{namespace}", params={}, headers=build_hf_headers()))


def cancel(job_id: str, namespace: str) -> None:
    api = _api()
    _ask(lambda: api.cancel_job(job_id=job_id, namespace=namespace))


def log_tail(job_id: str, namespace: str, lines: int) -> str:
    """The last lines a job printed so far, without waiting for more."""
    api = _api()
    if not _follows_only(api):
        found = _ask(
            lambda: list(
                api.fetch_job_logs(job_id=job_id, namespace=namespace, follow=False, tail=lines)
            )
        )
    else:
        found = _ask(lambda: _stream_tail(job_id, namespace, lines))
    return mask("\n".join(_readable("\n".join(found))[-lines:]))


def _stream_tail(job_id: str, namespace: str, lines: int) -> list[str]:
    """The 0.35 client follows a log until the job ends, hours later: read the stream here, and
    stop when it goes quiet."""
    from huggingface_hub.utils import build_hf_headers, get_session

    found: deque[str] = deque(maxlen=lines)
    until = time.monotonic() + LOG_TOTAL_S
    response = get_session().get(
        f"{HUB}/api/jobs/{namespace}/{job_id}/logs",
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
    api = _api()
    from huggingface_hub import hf_hub_download

    # The download alone may answer from the cache, for data that is gone or not ours to read.
    _ask(lambda: api.repo_info(repo_id, revision=revision, repo_type="dataset"))
    file = _ask(
        lambda: hf_hub_download(repo_id, "meta/info.json", repo_type="dataset", revision=revision)
    )
    try:
        info = json.loads(Path(file).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise Rejected("the dataset's meta/info.json cannot be read") from None
    return info if isinstance(info, dict) else {}


def create_model(repo_id: str) -> None:
    """A new private repository. Also shows, before anything is paid for, that this login may
    write: a job that cannot save its model is money lost."""
    api = _api()
    _ask(lambda: api.create_repo(repo_id, repo_type="model", private=True, exist_ok=False))


def model_revision(repo_id: str) -> str | None:
    """The commit of a finished model, or None while files are missing."""
    api = _api()
    info = _ask(lambda: api.repo_info(repo_id, repo_type="model"))
    files, commit = getattr(info, "siblings", None), commit_id(getattr(info, "sha", None))
    if files is None or commit is None:  # says nothing about what is there
        raise NoAnswer("Hugging Face answered without the files of the model")
    names = {getattr(item, "rfilename", None) for item in files}
    return commit if MODEL_FILES <= names else None
