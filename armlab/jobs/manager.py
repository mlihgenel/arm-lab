"""Start jobs, queue them, and notice dead ones. Runs inside the agent."""

from __future__ import annotations

import logging
import subprocess
import sys
import threading
from collections.abc import Callable
from typing import Any

from armlab import oscompat
from armlab.jobs import ACTIVE, KINDS, Store, now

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
        with self._lock:
            if self._recording() is not None:
                raise Refused("finish the recording first")
            if dataset and any(
                r["dataset"] == dataset and r["state"] in ACTIVE for r in self.store.list()
            ):
                raise Refused(f"another job is working on {dataset!r}")
            record = self.store.new(kind, dataset, params)
            log.info("job %s queued: %s %s", record["id"], kind, dataset or "")
            self._start_next()
        return record

    def cancel(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            record = self.store.get(job_id)
            if record["state"] not in ACTIVE:
                raise Refused("the job is not running")
            self.store.request_cancel(job_id)
            if record["state"] == "queued" and job_id not in self._procs:
                record.update(state="cancelled", finished_at=now())
                self.store.write(record)
        return record

    def poll(self) -> None:
        """Mark jobs whose process died, then start the next waiting one."""
        with self._lock:
            for record in self.store.list():
                if record["state"] not in ACTIVE:
                    continue
                proc = self._procs.get(record["id"])
                if proc is not None:
                    dead = proc.poll() is not None
                else:  # started by an agent that has since restarted
                    dead = record["state"] == "running" and not oscompat.pid_alive(record["pid"])
                if not dead:
                    continue
                record = self.store.get(record["id"])  # it may have finished meanwhile
                if record["state"] in ACTIVE:
                    record.update(
                        state="lost",
                        message="the job process ended unexpectedly",
                        finished_at=now(),
                    )
                    self.store.write(record)
                    log.warning("job %s lost", record["id"])
                self._procs.pop(record["id"], None)
            self._start_next()

    def _start_next(self) -> None:
        """One job at a time: they compete for the same disk and network. Caller holds the lock."""
        records = self.store.list()[::-1]  # oldest first
        for record in records:
            if record["state"] == "running":
                return
            proc = self._procs.get(record["id"])
            if record["state"] == "queued" and proc is not None and proc.poll() is None:
                return  # started, not yet reporting
        for record in records:
            if record["state"] == "queued" and record["id"] not in self._procs:
                self._spawn(record)
                return

    def _spawn(self, record: dict[str, Any]) -> None:
        command = [sys.executable, "-m", "armlab.jobs.runner", record["id"], str(self.store.folder)]
        with self.store.log_path(record["id"]).open("ab") as out:
            self._procs[record["id"]] = oscompat.detached_popen(
                command, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT
            )
