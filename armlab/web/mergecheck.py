"""Whether chosen datasets can be merged, worked out in a process of its own: reading their
episodes would otherwise take the interpreter from the control loop and the event loop."""

from __future__ import annotations

import json
import logging
import subprocess
import sys
import threading

from armlab.jobs.manager import Refused

log = logging.getLogger(__name__)
COMMAND = ("-m", "armlab.jobs.merge_datasets")
TIMEOUT_S = 300
FAILED = "These datasets could not be compared. Check the agent log."


class MergeCheck:
    """One check at a time: only the newest choice matters, so it ends the one before."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None

    def run(self, params: dict) -> dict:
        """The answer of ``merge_datasets.check``. ImportError when a package is missing;
        ``Refused`` when there is no answer."""
        with self._lock:
            self._end()
            proc = self._proc = subprocess.Popen(
                [sys.executable, *COMMAND],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
        try:
            out, err = proc.communicate(json.dumps(params).encode(), timeout=TIMEOUT_S)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
            raise Refused("Comparing these datasets takes too long.") from None
        finally:
            with self._lock:
                newest = self._proc is proc
                if newest:
                    self._proc = None
        if not newest:
            raise Refused("A newer check replaced this one.")
        try:
            answer = json.loads(out.decode("utf-8").splitlines()[-1])
        except (ValueError, IndexError):
            log.warning("merge check failed: %s", err.decode("utf-8", "replace")[-2000:])
            raise Refused(FAILED) from None
        if "missing" in answer:
            raise ImportError(answer["missing"])
        if "error" in answer:
            raise Refused(answer["error"])
        return answer["plan"]

    def close(self) -> None:
        with self._lock:
            self._end()

    def _end(self) -> None:
        proc, self._proc = self._proc, None
        if proc is not None:
            proc.kill()  # it only reads
