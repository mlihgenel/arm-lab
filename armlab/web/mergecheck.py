"""Whether chosen datasets can be merged, worked out in a process of its own: reading their
episodes would otherwise take the interpreter from the control loop and the event loop."""

from __future__ import annotations

import json
import logging
import subprocess
import threading
from collections.abc import Callable

from armlab import oscompat
from armlab.jobs.manager import Refused

log = logging.getLogger(__name__)


class OneCheck:
    """One check at a time: only the newest choice matters, so it ends the one before."""

    COMMAND: tuple[str, ...]
    ANSWER: str  # the field of what the process says that holds the answer
    TIMEOUT_S: float
    FAILED: str
    SLOW: str

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None

    def run(self, params: dict, given_up: Callable[[], bool] = lambda: False) -> dict:
        """What the process answers to ``params``. ImportError when a package is missing;
        ``Refused`` when there is no answer. ``given_up``: whoever asked is gone; who makes it true
        calls ``close`` after that."""
        with self._lock:
            if given_up():  # its thread came to it only now
                raise Refused("Nobody waits for this any more.")
            self._end()
            proc = self._proc = subprocess.Popen(
                self.COMMAND,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
        try:
            out, err = proc.communicate(json.dumps(params).encode(), timeout=self.TIMEOUT_S)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
            raise Refused(self.SLOW) from None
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
            log.warning("%s failed: %s", self.COMMAND[-1], err.decode("utf-8", "replace")[-2000:])
            raise Refused(self.FAILED) from None
        if "missing" in answer:
            raise ImportError(answer["missing"])
        if "error" in answer:
            raise Refused(answer["error"])
        return answer[self.ANSWER]

    def close(self) -> None:
        with self._lock:
            self._end()

    def _end(self) -> None:
        proc, self._proc = self._proc, None
        if proc is not None:
            proc.kill()  # it only reads


class MergeCheck(OneCheck):
    COMMAND = tuple(oscompat.module_command("armlab.jobs.merge_datasets"))
    ANSWER = "plan"
    TIMEOUT_S = 300
    FAILED = "These datasets could not be compared. Check the agent log."
    SLOW = "Comparing these datasets takes too long."
