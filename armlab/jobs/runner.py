"""One job in its own process: ``python -m armlab.jobs.runner <job id> <jobs folder>``."""

from __future__ import annotations

import contextlib
import importlib
import io
import logging
import os
import subprocess
import sys
import threading
import time
import traceback
from collections.abc import Callable
from pathlib import Path
from typing import IO, Any

from armlab import oscompat
from armlab.jobs import KINDS, Stopped, Store, mask, mask_job, now, runner_identity

CANCEL_POLL_S = 0.3


class _JobLog(io.TextIOBase):
    """Mask complete lines before writing them, including tokens split across writes."""

    def __init__(self, output: IO[str], redact: Callable[[str], str]) -> None:
        super().__init__()
        self._output = output
        self._redact = redact
        self._pending: dict[int, str] = {}
        self._lock = threading.Lock()

    @property
    def encoding(self) -> str:
        return self._output.encoding

    def write(self, text: str) -> int:
        thread = threading.get_ident()
        with self._lock:
            data = self._pending.pop(thread, "") + text
            end = max(data.rfind("\n"), data.rfind("\r")) + 1
            if end:
                self._output.write(self._redact(data[:end]))
                self._output.flush()
            if end < len(data):
                self._pending[thread] = data[end:]
        return len(text)

    def flush(self) -> None:
        with self._lock:
            if not self._output.closed:
                self._output.flush()

    def finish(self) -> None:
        with self._lock:
            for partial in self._pending.values():
                self._output.write(self._redact(partial) + "\n")
            self._pending.clear()
            self._output.flush()


def _relay_child_output(pipe: IO[bytes], output: IO[str]) -> None:
    with io.TextIOWrapper(pipe, encoding="utf-8", errors="replace", newline="") as text:
        for line in text:
            output.write(line)


class Context:
    """What a job may do: report progress, log, and run child processes."""

    def __init__(self, store: Store, record: dict[str, Any]) -> None:
        self.store = store
        self.record = record
        self.transfer_path = store.transfer_path(record["id"])
        self._lock = threading.Lock()
        self._child: subprocess.Popen | None = None
        self._finished = threading.Event()
        self._committing = False
        self._asked: threading.Event | None = None
        self._written = 0.0

    def progress(self, fraction: float | None, phase: str) -> None:
        with self._lock:
            if phase == self.record["phase"] and time.monotonic() - self._written < 1.0:
                return
            self._written = time.monotonic()
            self.record.update(progress=fraction, phase=phase)
            self.store.write(self.record)

    def log(self, line: str) -> None:
        print(mask(line), flush=True)

    def run(self, command: list[str], **kwargs: Any) -> int:
        """Run a program whose output goes to the job log; killed if the job is cancelled."""
        with self.child(command, **kwargs) as child:
            return child.wait()

    @contextlib.contextmanager
    def child(self, command: list[str], **kwargs: Any):
        self.log("$ " + " ".join(command))
        with self._lock:
            child = self._child = subprocess.Popen(
                command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **kwargs
            )
        try:
            with child:
                assert child.stdout is not None
                output = threading.Thread(
                    target=_relay_child_output, args=(child.stdout, sys.stdout), daemon=True
                )
                output.start()
                try:
                    yield child
                except BaseException:
                    with contextlib.suppress(ProcessLookupError):
                        child.kill()
                    raise
                finally:
                    if child.stdin is not None:
                        with contextlib.suppress(BrokenPipeError):
                            child.stdin.close()
                    child.wait()
                    output.join()
        finally:
            with self._lock:
                self._child = None

    def begin_commit(self) -> None:
        """Let the job finish an on-disk replacement once it begins."""
        with self._lock:
            self._committing = True

    def stop_when_asked(self) -> threading.Event:
        """From now on a cancel only sets this event: the job closes its files and raises
        ``Stopped`` itself."""
        with self._lock:
            self._asked = self._asked or threading.Event()
            return self._asked

    def _finish(self, state: str, **changes: Any) -> bool:
        """Caller holds the context lock. Persist exactly one terminal state."""
        if self.record["state"] != "running":
            return False
        with self.store.transaction():
            self.record.update(state=state, finished_at=now(), **changes)
            self.store.write(self.record)
        self._finished.set()
        return True

    def finish(self, state: str, **changes: Any) -> bool:
        with self._lock:
            return self._finish(state, **changes)

    def _watch_cancel(self) -> None:
        while not self.store.cancel_requested(self.record["id"]):
            if self._finished.wait(CANCEL_POLL_S):
                return
        with self._lock:
            if self._committing or self.record["state"] != "running":
                return
            if self._asked is not None:
                self._asked.set()
                return
            child = self._child
            if child is not None:
                with contextlib.suppress(OSError):
                    child.kill()
                child.wait()
            self.log("cancelled")
            self._finish("cancelled")
            os._exit(0)  # a blocking upload cannot be interrupted any other way


def run_job(store: Store, job_id: str) -> int:
    with store.transaction():
        record = store.get(job_id)
        if record["state"] != "queued":
            return 0 if record["state"] == "cancelled" else 1
        pid = os.getpid()
        # A Windows venv redirector starts the interpreter as its child. The queue
        # reservation can therefore belong to our parent until we publish our own PID.
        launch_pid = record.get("pid")
        if launch_pid not in (None, pid) and launch_pid != os.getppid():
            return 1
        if store.cancel_requested(job_id):
            record.update(state="cancelled", finished_at=now())
            store.write(record)
            return 0
        record.update(
            state="running",
            pid=pid,
            started_at=now(),
            process_started=runner_identity(pid, job_id),
        )
        store.write(record)
    ctx = Context(store, record)
    threading.Thread(target=ctx._watch_cancel, name="job-cancel", daemon=True).start()
    try:
        module = importlib.import_module(KINDS[record["kind"]])
        params = record["params"]
        if "dataset_id" in params:
            from armlab.recording import verify_dataset

            verify_dataset(Path(params["path"]), params["dataset_id"])
        result = module.run(params, ctx)
    except Stopped as exc:
        message = mask_job(str(exc), record, store.folder) or None
        ctx.finish(exc.state, message=message, result=exc.result)
        return 0 if exc.state == "cancelled" else 1
    except BaseException as exc:  # noqa: BLE001 - everything ends up in the record
        traceback.print_exc()
        ctx.finish("failed", message=mask_job(str(exc) or type(exc).__name__, record, store.folder))
        return 1
    said = result.get("message") if isinstance(result, dict) else None
    ctx.finish("done", progress=1.0, result=result, message=said)
    return 0


def main(argv: list[str] | None = None) -> int:
    job_id, folder = argv if argv is not None else sys.argv[1:]
    store = Store(Path(folder))
    oscompat.lower_process_priority()  # the control loop comes first
    from armlab.recording import quiet_torchcodec

    quiet_torchcodec()  # the agent's own filter does not reach this process
    with store.log_path(job_id).open("a", encoding="utf-8", newline="") as output:
        record = store.get(job_id)
        log = _JobLog(output, lambda text: mask_job(text, record, store.folder))
        with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
            logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
            try:
                return run_job(store, job_id)
            finally:
                log.finish()


if __name__ == "__main__":
    raise SystemExit(main())
