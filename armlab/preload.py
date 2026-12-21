"""Load slow libraries in a background thread, once per process.

Importing LeRobot's dataset code (with PyTorch) takes seconds. The agent starts it when a real
device's worker starts, so that Connect usually finds it done.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable

log = logging.getLogger(__name__)


class Preload:
    def __init__(self, load: Callable[[], None]) -> None:
        self._load = load
        self._done = threading.Event()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        with self._lock:
            if self._thread is not None:
                return
            self._thread = threading.Thread(target=self._run, name="armlab-preload", daemon=True)
            self._thread.start()

    def running(self) -> bool:
        return self._thread is not None and not self._done.is_set()

    def wait(self, timeout: float | None = None) -> bool:
        """True once the load has ended, however it ended."""
        return self._done.wait(timeout)

    def _run(self) -> None:
        try:
            self._load()
        except Exception:  # noqa: BLE001 - whoever needs the library reports what is wrong
            log.warning("could not load the recording libraries", exc_info=True)
        finally:
            self._done.set()


_shared: dict[Callable[[], None], Preload] = {}
_shared_lock = threading.Lock()


def shared(load: Callable[[], None]) -> Preload:
    """The one loader of ``load`` in this process: a later worker does not load again."""
    with _shared_lock:
        return _shared.setdefault(load, Preload(load))
