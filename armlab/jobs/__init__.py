"""Long tasks (upload, copy, dataset editing) that run outside the agent.

Each job is a separate process (``python -m armlab.jobs.runner``), so it never shares the
interpreter with the control loop, and it keeps running if the agent restarts. Its state is one
JSON file in ``<state>/jobs/``, with the output next to it.

Only one side writes a record: the manager while the job waits to start (or after its runner
died), the runner while it runs. Cancelling is a flag file the runner watches.
"""

from __future__ import annotations

import json
import re
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from armlab import oscompat, paths

ACTIVE = ("queued", "running")
FINISHED = ("done", "failed", "cancelled", "lost")
READ_ATTEMPTS = 10
# kind -> module with ``run(params, ctx) -> dict``
KINDS = {
    "sleep": "armlab.jobs.sleep",  # for tests
    "delete_episodes": "armlab.jobs.delete_episodes",
    "hub_push": "armlab.hub",
    "ssh_send": "armlab.targets",
}
_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_TOKEN = re.compile(r"hf_[A-Za-z0-9]{10,}")


def _readable(output: str) -> list[str]:
    """Terminal output as plain lines: progress bars redraw with carriage returns and cursor
    codes, which a web page or a file viewer would show as garbage."""
    plain = _ANSI.sub("", output).replace("\r", "\n")
    return [line.rstrip() for line in plain.split("\n") if line.strip()]


def jobs_dir() -> Path:
    return paths.state_dir() / "jobs"


def mask(text: str) -> str:
    """Hide Hugging Face tokens that a library might print."""
    return _TOKEN.sub("hf_***", text)


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


class Store:
    def __init__(self, folder: Path | None = None) -> None:
        self.folder = folder or jobs_dir()

    def _file(self, job_id: str, suffix: str) -> Path:
        if not re.fullmatch(r"[0-9a-f]{12}", job_id):
            raise KeyError(job_id)
        return self.folder / f"{job_id}{suffix}"

    def log_path(self, job_id: str) -> Path:
        return self._file(job_id, ".log")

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
                return json.loads(file.read_text(encoding="utf-8"))
            except FileNotFoundError:
                break
            except (OSError, ValueError):
                # Windows refuses a read while the other process replaces the file. A record
                # must not seem to vanish: the manager would start a second job.
                time.sleep(0.01 * (attempt + 1))
        raise KeyError(job_id)

    def list(self) -> list[dict[str, Any]]:
        """All jobs, newest first."""
        records = []
        for file in self.folder.glob("*.json") if self.folder.is_dir() else []:
            try:
                records.append(self.get(file.stem))
            except KeyError:
                continue
        records.sort(key=lambda r: (r.get("created_at") or "", r["id"]), reverse=True)
        return records

    def log_tail(self, job_id: str, lines: int = 200) -> str:
        try:
            data = self.log_path(job_id).read_bytes()[-64_000:]
        except FileNotFoundError:
            return ""
        return mask("\n".join(_readable(data.decode("utf-8", "replace"))[-lines:]))

    def request_cancel(self, job_id: str) -> None:
        self._file(job_id, ".cancel").touch()

    def cancel_requested(self, job_id: str) -> bool:
        return self._file(job_id, ".cancel").exists()


def busy_dataset(name: str, store: Store | None = None) -> bool:
    """Whether a waiting or running job works on this dataset."""
    return any(r["dataset"] == name and r["state"] in ACTIVE for r in (store or Store()).list())
