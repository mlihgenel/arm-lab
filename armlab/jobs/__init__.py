"""Long tasks (upload, copy, dataset editing) that run outside the agent.

Each job is a separate process (``python armlab.jobs.runner``), so it never shares the
interpreter with the control loop, and it keeps running if the agent restarts. Its state is one
JSON file in ``<state>/jobs/``, with the output next to it.

The manager, runner and CLI share a lock for queue transitions. A running job watches for
cancellation requests while reporting progress.
"""

from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

from armlab import oscompat, paths

ACTIVE = ("queued", "running")
READ_ATTEMPTS = 10
# kind -> module with ``run(params, ctx) -> dict``
KINDS = {
    "import_hub": "armlab.jobs.import_hub",
    "import_folder": "armlab.jobs.import_folder",
    "pull_model": "armlab.jobs.pull_model",
    "sleep": "armlab.jobs.sleep",  # for tests
    "delete_episodes": "armlab.jobs.delete_episodes",
    "merge_datasets": "armlab.jobs.merge_datasets",
    "hub_push": "armlab.hub",
    "ssh_send": "armlab.targets",
    "sim_generate": "armlab.jobs.sim_generate",
    "sim_exam": "armlab.jobs.sim_exam",
}
_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
# One expression, so that a key goes as a whole also when another one seems to be inside of it:
# of armlab.assistant.keys, of Anthropic or OpenAI, and of Hugging Face.
_KEY = re.compile(r"(armlab_)[A-Za-z0-9_-]{43}|(\bsk-)[A-Za-z0-9_-]{16,}|(hf_)[A-Za-z0-9]{10,}")
_HTTP_AUTH = re.compile(r"(?i)(\b(?:bearer|basic)\s+)[A-Za-z0-9._~+/=-]+")
_URL_LOGIN = re.compile(r"(https?://)[^\s/@]+@")
# Who has a signed link can read the file behind it, without any login.
_SIGNED = re.compile(
    r"""(?i)(https?://[^\s?"'<>]+\?)(?=[^\s"'<>]*(?:signature|x-amz-credential)=)[^\s"'<>]+"""
)
_SECRET_FIELD = re.compile(
    r"""(?ix)
    (\b(?:[\w-]*token|[\w-]*password|[\w-]*secret|[\w-]*api[-_]?key)['"]?\s*[:=]\s*)
    (?:"[^"\r\n]*"|'[^'\r\n]*'|[^\s&,;\]}]+)
    """
)


class Stopped(Exception):
    """A job ends early but in order: as ``cancelled`` or ``failed``, with what it did in
    ``result``."""

    def __init__(self, state: str, message: str = "", result: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.state = state
        self.result = result


def _readable(output: str) -> list[str]:
    """Terminal output as plain lines: progress bars redraw with carriage returns and cursor
    codes, which a web page or a file viewer would show as garbage."""
    plain = _ANSI.sub("", output).replace("\r", "\n")
    return [line.rstrip() for line in plain.split("\n") if line.strip()]


def jobs_dir() -> Path:
    return paths.state_dir() / "jobs"


def mask_keys(text: str) -> str:
    """Hide what can only be a key. For words of a person: "a basic pick and place" stays."""
    return _KEY.sub(lambda found: f"{found[found.lastindex or 0]}***", text)


def mask(text: str) -> str:
    """Hide credentials that a job or a library might print."""
    text = mask_keys(text)
    text = _HTTP_AUTH.sub(r"\1***", text)
    text = _URL_LOGIN.sub(r"\1***@", text)
    text = _SIGNED.sub(r"\1***", text)
    return _SECRET_FIELD.sub(r"\1***", text)


def _windows_path(path: str) -> bool:
    return PureWindowsPath(path).is_absolute() and not PurePosixPath(path).is_absolute()


def mask_paths(
    text: str, *locations: str | Path, labels: dict[str | Path, str] | None = None
) -> str:
    """Hide local paths (including paths written on another OS) and credentials in panel data.

    ``labels`` names some paths (``{data_dir: "[data folder]"}``) so a hint such as "make
    [data folder] writable" stays actionable; every other path becomes ``[local path]``.
    """
    named = {str(path): label for path, label in (labels or {}).items()}
    private = {str(Path.home()), *(str(location) for location in locations), *named}
    for path in sorted(private - {"", "/", "\\"}, key=len, reverse=True):
        label = named.get(path, "[local path]")
        if _windows_path(path):
            parts = [re.escape(part) for part in re.split(r"[\\/]+", path) if part]
            text = re.sub(
                r"[\\/]+".join(parts), lambda _, label=label: label, text, flags=re.IGNORECASE
            )
            continue
        for spelling in {path, path.replace("\\", "/"), path.replace("\\", "\\\\")}:
            text = text.replace(spelling, label)
    return mask(text)


def mask_job(text: str, record: dict[str, Any], folder: Path) -> str:
    params = record.get("params") or {}
    more = params.get("paths")
    private: list[str | Path] = [folder]
    # A job record may come from the other OS family (a Windows panel on a Linux robot).
    for source in (
        params.get("path"),
        params.get("write_root"),
        *(more if isinstance(more, list) else []),
    ):
        if isinstance(source, str) and (
            PurePosixPath(source).is_absolute() or PureWindowsPath(source).is_absolute()
        ):
            private.append(source.rstrip("/\\"))
    return mask_paths(text, *private)


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


@contextmanager
def _file_lock(path: Path, *, blocking: bool = True) -> Iterator[bool]:
    """The OS releases the lock if its owner exits. Keep the file so every caller locks it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as stream:
        try:
            if oscompat.WINDOWS:
                import msvcrt

                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK if blocking else msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(stream, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        except OSError as exc:
            if blocking or exc.errno not in (errno.EACCES, errno.EAGAIN):
                raise
            yield False
        else:
            yield True


def runner_identity(pid: int, job_id: str) -> str | None:
    return oscompat.process_identity(pid, f" armlab.jobs.runner {job_id} ")


def runner_state(record: dict[str, Any]) -> bool | None:
    """Is the job's process still the recorded runner? None when that cannot be told now
    (the process list could not be read): that is not the same as gone."""
    pid = record.get("pid")
    if not isinstance(pid, int):
        return False
    return oscompat.same_process(
        pid, f" armlab.jobs.runner {record['id']} ", record.get("process_started")
    )


def runner_alive(record: dict[str, Any]) -> bool:
    """Whether the runner may still be running: an unreadable process list counts as alive, so
    one failed query cannot free the dataset of a job that is still working on it."""
    return runner_state(record) is not False


class Store:
    def __init__(self, folder: Path | None = None) -> None:
        self.folder = folder or jobs_dir()

    def _file(self, job_id: str, suffix: str) -> Path:
        if not re.fullmatch(r"[0-9a-f]{12}", job_id):
            raise KeyError(job_id)
        return self.folder / f"{job_id}{suffix}"

    def log_path(self, job_id: str) -> Path:
        return self._file(job_id, ".log")

    def transfer_path(self, job_id: str) -> Path:
        return self._file(job_id, ".transfer")

    def transaction(self):
        return _file_lock(self.folder / ".queue.lock")

    def foreground_lock(self, name: str):
        key = hashlib.sha256(os.fsencode(same_name(name))).hexdigest()
        return _file_lock(self.folder / f".foreground-{key}.lock", blocking=False)

    def new(self, kind: str, dataset: str | None, params: dict[str, Any]) -> dict[str, Any]:
        record = {
            "id": uuid.uuid4().hex[:12],
            "kind": kind,
            "dataset": dataset,
            "params": params,
            "state": "queued",
            "progress": None,
            "phase": None,
            "message": None,
            "pid": None,
            "process_started": None,
            "result": None,
            "created_at": now(),
            "started_at": None,
            "finished_at": None,
        }
        self.write(record)
        return record

    def write(self, record: dict[str, Any]) -> None:
        oscompat.atomic_write_text(
            self._file(record["id"], ".json"),
            json.dumps(record, indent=2, ensure_ascii=False),
            durable=False,
        )

    def get(self, job_id: str) -> dict[str, Any]:
        file = self._file(job_id, ".json")
        for attempt in range(READ_ATTEMPTS):
            try:
                record = json.loads(file.read_text(encoding="utf-8"))
            except FileNotFoundError:
                break
            except (OSError, ValueError):
                # Windows refuses a read while the other process replaces the file. A record
                # must not seem to vanish: the manager would start a second job.
                time.sleep(0.01 * (attempt + 1))
            else:
                # Whatever is in the file, it must be this job's record: a copy or a stray file
                # holding another job's id would be taken for that job (and pruned as it).
                if (
                    isinstance(record, dict)
                    and record.get("id") == job_id
                    and isinstance(record.get("state"), str)
                    and isinstance(record.get("dataset"), (str, type(None)))
                    and isinstance(record.get("created_at") or "", str)
                    and isinstance(record.get("pid"), (int, type(None)))
                ):
                    return record
                break
        raise KeyError(job_id)

    def scan(self) -> tuple[list[dict[str, Any]], list[str]]:
        """All jobs, newest first, and the ids of records that are there but cannot be read."""
        records: list[dict[str, Any]] = []
        unreadable: list[str] = []
        for file in self.folder.glob("*.json") if self.folder.is_dir() else []:
            try:
                records.append(self.get(file.stem))
            except KeyError:
                unreadable.append(file.stem)
        records.sort(key=lambda r: (r.get("created_at") or "", r["id"]), reverse=True)
        return records, unreadable

    def list(self) -> list[dict[str, Any]]:
        """All jobs, newest first."""
        return self.scan()[0]

    def guess_datasets(self, job_id: str) -> frozenset[str]:
        """The datasets a record that cannot be parsed names, read from its raw text. A damaged
        record of a live job must still keep its datasets busy."""
        try:
            text = self._file(job_id, ".json").read_text(encoding="utf-8", errors="replace")
        except (OSError, KeyError):
            return frozenset()
        names = re.findall(r'"dataset"\s*:\s*"([^"\\]+)"', text)[:1]
        paths = re.search(r'"paths"\s*:\s*\[([^\]]*)', text)
        for path in re.findall(r'"([^"]+)"', paths.group(1)) if paths else []:
            names.append(re.split(r"[\\/]+", path)[-1])
        return frozenset(same_name(Path(name).name) for name in names)

    def log_tail(self, job_id: str, lines: int = 200) -> str:
        record = self.get(job_id)
        try:
            data = self.log_path(job_id).read_bytes()[-64_000:]
        except FileNotFoundError:
            return ""
        text = "\n".join(_readable(data.decode("utf-8", "replace"))[-lines:])
        return mask_job(text, record, self.folder)

    def request_cancel(self, job_id: str) -> dict[str, Any] | None:
        with self.transaction():
            record = self.get(job_id)
            if record["state"] not in ACTIVE:
                return None
            if record["state"] == "queued":
                record.update(state="cancelled", finished_at=now())
                self.write(record)
            else:
                self._file(job_id, ".cancel").touch()
            return record

    def cancel_requested(self, job_id: str) -> bool:
        return self._file(job_id, ".cancel").exists()


def same_name(name: str) -> str:
    """A dataset name as the lock and busy checks compare it (macOS and Windows ignore case)."""
    return os.path.normcase(name).casefold()


def held_names(dataset: str | None, params: Any) -> frozenset[str]:
    """Every dataset a job works on, as ``same_name`` writes them: the one it is about, and the
    ``paths`` it reads (a merge)."""
    paths = params.get("paths") if isinstance(params, dict) else None
    names = [dataset] if dataset else []
    names += [p for p in paths if isinstance(p, str)] if isinstance(paths, list) else []
    return frozenset(same_name(Path(name).name) for name in names)


def busy_dataset(name: str, store: Store | None = None) -> bool:
    """Whether a foreground command or a queued or live job works on this dataset."""
    store = store or Store()
    name = Path(name).name
    with store.foreground_lock(name) as available:
        return not available or _dataset_has_job(name, store)


def _dataset_has_job(name: str, store: Store) -> bool:
    records, unreadable = store.scan()
    if any(
        same_name(name) in held_names(r["dataset"], r.get("params"))
        and (r["state"] == "queued" or (r["state"] == "running" and runner_alive(r)))
        for r in records
    ):
        return True
    # A record that cannot be parsed may still name its dataset in its raw text: stay away from
    # it (remove the damaged file from the jobs folder to release the dataset).
    return any(same_name(name) in store.guess_datasets(job_id) for job_id in unreadable)


class DatasetBusy(RuntimeError):
    """A foreground command or job already holds the dataset."""


@contextmanager
def lock_dataset(path: Path, store: Store | None = None) -> Iterator[None]:
    """Reserve a closed dataset for foreground work, including on read-only roots."""
    store = store or Store()
    path = path.resolve()
    with store.foreground_lock(path.name) as acquired:
        if not acquired:
            raise DatasetBusy(f"another job or command is working on {path.name!r}")
        with store.transaction():
            if _dataset_has_job(path.name, store):
                raise DatasetBusy(f"another job or command is working on {path.name!r}")
        yield
