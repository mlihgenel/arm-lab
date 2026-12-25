"""Start jobs, queue them, and notice dead ones. Runs inside the agent."""

from __future__ import annotations

import contextlib
import logging
import shutil
import subprocess
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from armlab import oscompat
from armlab.jobs import (
    ACTIVE,
    KINDS,
    Store,
    _dataset_has_job,
    busy_dataset,
    held_names,
    import_stage,
    now,
    runner_identity,
    runner_state,
    same_name,
)

log = logging.getLogger(__name__)

POLL_S = 1.0
KEEP_FINISHED = 200  # finished jobs kept in the history (json, log and cancel files)
FINISHED = ("done", "failed", "cancelled", "lost")  # states that may be pruned


class Refused(Exception):
    """The job must not be started now; the message says why."""


class ReviewAgain(Refused):
    """What the user approved has changed: the panel shows a new preview."""


class JobManager:
    def __init__(
        self,
        store: Store | None = None,
        *,
        recording: Callable[[], str | None] = lambda: None,  # dataset being recorded
        model_running: Callable[[], bool] = lambda: False,  # a trained model drives the arm
        write_root: Callable[[], str | Path | None] = lambda: None,
        kinds: tuple[str, ...] = tuple(k for k in KINDS if k != "sleep"),
    ) -> None:
        self._write_root = write_root
        self.store = store or Store()
        self.kinds = kinds
        self._recording = recording
        self._model_running = model_running
        self._lock = threading.Lock()
        self._procs: dict[str, subprocess.Popen] = {}
        # datasets of every queued or live job (job id -> names), for the worker thread
        self._busy_jobs: dict[str, frozenset[str]] = {}
        self._quit = threading.Event()
        self._thread: threading.Thread | None = None
        self._paused = False

    def start(self, *, paused: bool = False) -> None:
        with self._lock:
            self._paused = paused
        if self._thread is not None and self._thread.is_alive():
            return
        self._quit.clear()
        with contextlib.suppress(Exception):
            self.poll()  # fills the busy set before the first recording can ask
        self._thread = threading.Thread(target=self._loop, name="armlab-jobs", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Stop watching. Running jobs go on by themselves."""
        self._quit.set()
        if self._thread is not None:
            self._thread.join(5)

    def resume(self) -> None:
        with self._lock:
            self._paused = False

    def pause_if_idle(self) -> bool:
        """Prevent queue admission and spawning while the runtime is in setup."""
        with self._lock, self.store.transaction():
            if not self._idle():
                return False
            self._paused = True
            return True

    def is_idle(self) -> bool:
        """Whether `pause_if_idle` would succeed now."""
        with self._lock, self.store.transaction():
            return self._idle()

    def _idle(self) -> bool:
        records, unreadable = self.store.scan()
        return not unreadable and not any(
            r["state"] in ACTIVE
            or self.store.transfer_path(r["id"]).is_dir()
            or import_stage.pending(r, self._write_root)
            for r in records
        )

    def _loop(self) -> None:
        while not self._quit.wait(POLL_S):
            try:
                self.poll()
            except Exception:  # noqa: BLE001
                log.exception("job poll failed")

    def ensure_ready(self) -> None:
        """Raise ``Refused`` while setup, a recording or a running model holds jobs back."""
        if self._paused:
            raise Refused("Finish setup before starting jobs.")
        if self._recording() is not None:
            raise Refused("finish the recording first")
        if self._model_running():
            raise Refused("stop the running model first")

    def submit(self, kind: str, dataset: str | None, params: dict[str, Any]) -> dict[str, Any]:
        if kind not in self.kinds:
            raise Refused(f"unknown job kind {kind!r}")
        with self._lock, self.store.transaction():
            self.ensure_ready()
            names = [dataset] if dataset else []
            names += [Path(p).name for p in params.get("paths") or []]
            for name in names:
                if busy_dataset(name, self.store) or self._known_busy(name):
                    raise Refused(f"another job or command is working on {name!r}")
            record = self.store.new(kind, dataset, params)
            if names:
                self._busy_jobs[record["id"]] = held_names(dataset, params)
            if self._recording() is not None:
                # A recording began while this was being queued. Whichever of the two looks
                # second sees the other: the recording sets its name before it reads this set.
                record.update(state="cancelled", finished_at=now(), message="a recording began")
                self.store.write(record)
                raise Refused("finish the recording first")
            for name in names:
                with self.store.foreground_lock(Path(name).name) as free:
                    if not free:  # a delete or a recording start took the name meanwhile
                        record.update(state="cancelled", finished_at=now(), message="busy")
                        self.store.write(record)
                        self._busy_jobs.pop(record["id"], None)
                        raise Refused(f"another job or command is working on {name!r}")
            log.info("job %s queued: %s %s", record["id"], kind, dataset or "")
            self._start_next()
        return record

    def dataset_busy(self, name: str) -> bool:
        """Like ``busy_dataset``, but cheap enough for the control thread: it reads no job file
        and runs no process (the list is refreshed by ``submit`` and every poll)."""
        name = Path(name).name
        with self.store.foreground_lock(name) as available:
            return not available or self._known_busy(name)

    @contextlib.contextmanager
    def exclusive(self, name: str, *, thorough: bool = False):
        """Hold a dataset's name for the caller (a recording opening, a delete): yields False when
        a foreground command or a job has it. Other jobs and commands see the lock and refuse.
        ``thorough`` also reads the job records (another manager may have queued a job): only for
        callers that are not the control thread."""
        name = Path(name).name
        with self.store.foreground_lock(name) as available:
            free = available and not self._known_busy(name)
            yield free and not (thorough and _dataset_has_job(name, self.store))

    def _known_busy(self, name: str) -> bool:
        return any(same_name(Path(name).name) in names for names in self._busy_jobs.values())

    def cancel(self, job_id: str) -> dict[str, Any]:
        record = self.store.request_cancel(job_id)
        if record is None:
            raise Refused("the job is not running")
        return record

    def poll(self) -> None:
        """Mark jobs whose process died, then start the next waiting one."""
        cleanup = []
        with self._lock, self.store.transaction():
            busy: dict[str, frozenset[str]] = {}
            records, unreadable = self.store.scan()
            for record in records:
                job_id = record["id"]
                proc = self._procs.get(job_id)
                exited = proc is not None and proc.poll() is not None
                if exited:
                    self._procs.pop(job_id, None)
                pid = record.get("pid")
                if record["state"] == "queued" and pid is None:
                    busy[job_id] = held_names(record["dataset"], record.get("params"))
                    continue
                transfer = self.store.transfer_path(job_id)
                active = record["state"] in ACTIVE
                stage = import_stage.pending(record, self._write_root)
                if not active and not transfer.is_dir() and stage is None:
                    continue
                # After handoff from a launcher, the record identifies the interpreter.
                if proc is not None and proc.pid == pid:
                    state: bool | None = not exited
                else:
                    state = runner_state(record)
                if state is None:
                    # The process list could not be read. Only a process that no longer exists
                    # proves the job is over; otherwise keep the dataset and the staging copy.
                    state = isinstance(pid, int) and oscompat.pid_alive(pid)
                if state:
                    busy[job_id] = held_names(record["dataset"], record.get("params"))
                    continue
                if stage is not None:
                    cleanup.append((stage, job_id))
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
            for job_id in unreadable:  # not readable just now: keep what it held before
                if job_id in self._busy_jobs:
                    busy.setdefault(job_id, self._busy_jobs[job_id])
                elif guessed := self.store.guess_datasets(job_id):  # never read: the raw text
                    busy.setdefault(job_id, guessed)
            self._busy_jobs = {job_id: names for job_id, names in busy.items() if names}
            self._prune(records)
            if not unreadable:  # with a record missing, the queue is not known: start nothing
                self._start_next(records)
        for stage, job_id in cleanup:
            try:
                import_stage.remove(stage, stage.parent, job_id)
            except (OSError, RuntimeError):
                log.warning("could not remove staging files for import %s", job_id)

    def _prune(self, records: list[dict[str, Any]]) -> None:
        """Keep the newest finished jobs; the history would otherwise grow for ever."""
        finished = [r for r in records if r["state"] in FINISHED]  # newest first
        for record in finished[KEEP_FINISHED:]:
            for suffix in (".json", ".log", ".cancel"):
                with contextlib.suppress(OSError, KeyError):
                    self.store._file(record["id"], suffix).unlink()

    def _start_next(self, records: list[dict[str, Any]] | None = None) -> None:
        """Start at most one job while idle. Caller holds the manager and store locks.
        ``records`` is the list the caller just worked from, newest first."""
        if self._paused or self._recording() is not None or self._model_running():
            return
        if records is None:
            records, unreadable = self.store.scan()
            if unreadable:  # a record is missing from the view: the queue is not known
                return
        records = records[::-1]  # oldest first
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
        command = [
            *oscompat.module_command("armlab.jobs.runner"),
            record["id"],
            str(self.store.folder),
        ]
        proc = self._procs[record["id"]] = oscompat.detached_popen(
            command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
        # Reserve the queue slot with the launched process until the runner takes over.
        record.update(pid=proc.pid, process_started=runner_identity(proc.pid, record["id"]))
        self.store.write(record)
