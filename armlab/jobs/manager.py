"""Start jobs, queue them, and notice dead ones. Runs inside the agent."""

from __future__ import annotations

import logging
import shutil
import subprocess
import sys
import threading
from collections.abc import Callable
from typing import Any

from armlab import oscompat
from armlab.jobs import ACTIVE, KINDS, Store, busy_dataset, now, runner_alive, runner_identity

log = logging.getLogger(__name__)

POLL_S = 1.0


class Refused(Exception):
    """The job must not be started now; the message says why."""


class JobManager:
    def __init__(
        self,
        store: Store | None = None,
        *,
        recording: Callable[[], str | None] = lambda: None,  # dataset being recorded
        kinds: tuple[str, ...] = tuple(k for k in KINDS if k != "sleep"),
    ) -> None:
        self.store = store or Store()
        self.kinds = kinds
        self._recording = recording
        self._lock = threading.Lock()
        self._procs: dict[str, subprocess.Popen] = {}
        self._quit = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="armlab-jobs", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Stop watching. Running jobs go on by themselves."""
        self._quit.set()
        if self._thread is not None:
            self._thread.join(5)

    def _loop(self) -> None:
        while not self._quit.wait(POLL_S):
            try:
                self.poll()
            except Exception:  # noqa: BLE001
                log.exception("job poll failed")

    def submit(self, kind: str, dataset: str | None, params: dict[str, Any]) -> dict[str, Any]:
        if kind not in self.kinds:
            raise Refused(f"unknown job kind {kind!r}")
        with self._lock, self.store.transaction():
            if self._recording() is not None:
                raise Refused("finish the recording first")
            if dataset and busy_dataset(dataset, self.store):
                raise Refused(f"another job or command is working on {dataset!r}")
            record = self.store.new(kind, dataset, params)
            log.info("job %s queued: %s %s", record["id"], kind, dataset or "")
            self._start_next()
        return record

    def cancel(self, job_id: str) -> dict[str, Any]:
        record = self.store.request_cancel(job_id)
        if record is None:
            raise Refused("the job is not running")
        return record

    def poll(self) -> None:
        """Mark jobs whose process died, then start the next waiting one."""
        with self._lock, self.store.transaction():
            for record in self.store.list():
                job_id = record["id"]
                proc = self._procs.get(job_id)
                exited = proc is not None and proc.poll() is not None
                if exited:
                    self._procs.pop(job_id, None)
                pid = record.get("pid")
                if record["state"] == "queued" and pid is None:
                    continue
                transfer = self.store.transfer_path(job_id)
                active = record["state"] in ACTIVE
                if not active and not transfer.is_dir():
                    continue
                # After handoff from a launcher, the record identifies the interpreter.
                alive = not exited if proc is not None and proc.pid == pid else runner_alive(record)
                if alive:
                    continue
                if transfer.is_dir() and not transfer.is_symlink():
                    try:
                        shutil.rmtree(transfer)
                    except OSError:
                        log.warning("could not remove staging files for job %s", job_id)
                if active:
                    record.update(
                        state="lost",
                        message="the job process ended unexpectedly",
                        finished_at=now(),
                    )
                    self.store.write(record)
                    log.warning("job %s lost", job_id)
            self._start_next()

    def _start_next(self) -> None:
        """Start at most one job while idle. Caller holds the manager and store locks."""
        if self._recording() is not None:
            return
        records = self.store.list()[::-1]  # oldest first
        for record in records:
            if record["state"] == "running" or (
                record["state"] == "queued" and record.get("pid") is not None
            ):
                return
        for record in records:
            if record["state"] == "queued":
                self._spawn(record)
                return

    def _spawn(self, record: dict[str, Any]) -> None:
        command = [sys.executable, "-m", "armlab.jobs.runner", record["id"], str(self.store.folder)]
        proc = self._procs[record["id"]] = oscompat.detached_popen(
            command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
        # Reserve the queue slot with the launched process until the runner takes over.
        record.update(pid=proc.pid, process_started=runner_identity(proc.pid, record["id"]))
        self.store.write(record)
