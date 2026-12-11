"""One job in its own process: ``python -m armlab.jobs.runner <job id> <jobs folder>``."""

from __future__ import annotations

import contextlib
import importlib
import logging
import os
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path
from typing import Any

from armlab import oscompat
from armlab.jobs import KINDS, Store, mask, now

CANCEL_POLL_S = 0.3


class Context:
    """What a job may do: report progress, log, and run child processes."""

    def __init__(self, store: Store, record: dict[str, Any]) -> None:
        self.store = store
        self.record = record
        self._lock = threading.Lock()
        self._child: subprocess.Popen | None = None
        self._written = 0.0

    def save(self, **changes: Any) -> None:
        with self._lock:
            self.record.update(changes)
            self.store.write(self.record)

    def progress(self, fraction: float | None, phase: str) -> None:
        if phase == self.record["phase"] and time.monotonic() - self._written < 1.0:
            return
        self._written = time.monotonic()
        self.save(progress=fraction, phase=phase)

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
            child = self._child = subprocess.Popen(command, **kwargs)
        try:
            with child:
                try:
                    yield child
                except BaseException:
                    with contextlib.suppress(ProcessLookupError):
                        child.kill()
                    raise
        finally:
            with self._lock:
                self._child = None

    def _watch_cancel(self) -> None:
        while not self.store.cancel_requested(self.record["id"]):
            time.sleep(CANCEL_POLL_S)
        child = self._child
        if child is not None:
            child.kill()
        self.log("cancelled")
        self.save(state="cancelled", finished_at=now())
        sys.stdout.flush()
        os._exit(0)  # a blocking upload cannot be interrupted any other way


def run_job(store: Store, job_id: str) -> int:
    record = store.get(job_id)
    if record["state"] != "queued":
        return 1
    ctx = Context(store, record)
    if store.cancel_requested(job_id):
        ctx.save(state="cancelled", finished_at=now())
        return 0
    ctx.save(state="running", pid=os.getpid(), started_at=now())
    threading.Thread(target=ctx._watch_cancel, name="job-cancel", daemon=True).start()
    try:
        module = importlib.import_module(KINDS[record["kind"]])
        result = module.run(record["params"], ctx)
    except BaseException as exc:  # noqa: BLE001 - everything ends up in the record
        traceback.print_exc()
        ctx.save(state="failed", message=mask(str(exc) or type(exc).__name__), finished_at=now())
        return 1
    ctx.save(state="done", progress=1.0, result=result, finished_at=now())
    return 0


def main(argv: list[str] | None = None) -> int:
    job_id, folder = argv if argv is not None else sys.argv[1:]
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    oscompat.lower_process_priority()  # the control loop comes first
    return run_job(Store(Path(folder)), job_id)


if __name__ == "__main__":
    raise SystemExit(main())
