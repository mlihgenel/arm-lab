"""The cameras after the first one: opening, reopening and closing them.

Reopening and closing run on one thread per camera, because a camera whose cable came loose may
keep its driver call for seconds or for ever. The control loop only starts these threads and looks
at what they left behind; it never waits for them, except for a moment at disconnect."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

log = logging.getLogger(__name__)


@dataclass
class _Camera:
    job: threading.Thread | None = None  # reopening or closing it
    error: str | None = None  # why the last try failed
    failures: int = 0  # in a row
    retry_at: float = 0.0
    stuck: bool = False  # the job still closes it for the connection before this one

    @property
    def busy(self) -> bool:
        return self.job is not None and self.job.is_alive()


class ExtraCameras:
    """``arm`` has ``open_extra_camera(key)``, ``close_extra_camera(key)`` and ``camera_ages()``.
    Every method but the thread bodies belongs to the worker thread."""

    def __init__(self, arm: Any, *, retry_s: tuple[float, ...], verify_s: float) -> None:
        self._arm = arm
        self._retry_s = retry_s
        self._verify_s = verify_s
        self._cameras: dict[str, _Camera] = {}
        self._closing = threading.Event()

    def open(self, keys: Iterable[str], now: float) -> dict[str, str]:
        """Open them for a new connection. Returns ``{camera: why}`` for those that did not open."""
        self._closing = threading.Event()
        failed = {}
        for key in keys:
            before = self._cameras.get(key)
            camera = self._cameras[key] = _Camera(retry_at=now + self._retry_s[0])
            if before is not None and before.busy:  # still stuck in the last connection
                camera.job, camera.stuck = before.job, True
                camera.error = failed[key] = "it is still being closed"
                continue
            try:
                self._arm.open_extra_camera(key)
            except Exception as exc:  # noqa: BLE001 - one dead camera must not stop the others
                camera.error = failed[key] = str(exc) or type(exc).__name__
        return failed

    def collect(self, now: float) -> None:
        """Note how the finished tries ended."""
        for key, camera in self._cameras.items():
            if camera.job is None or camera.job.is_alive():
                continue
            camera.job = None
            if camera.stuck:  # closed at last: it can be opened now
                camera.stuck, camera.error, camera.retry_at = False, None, now
                continue
            if camera.error is None:
                camera.failures = 0
                camera.retry_at = now + self._retry_s[0]
                log.info("camera %s reopened", key)
                continue
            wait = self._retry_s[min(camera.failures, len(self._retry_s) - 1)]
            camera.failures += 1
            camera.retry_at = now + wait
            log.warning(
                "camera %s could not be reopened (next try in %.0f s): %s", key, wait, camera.error
            )

    def reopen(self, keys: Iterable[str], now: float, *, at_once: bool = False) -> None:
        """Start reopening these cameras, each when its wait is over (``at_once``: now)."""
        self.collect(now)  # a try that has just ended must not swallow this one
        for key in keys:
            camera = self._cameras.get(key)
            if camera is None or camera.job is not None or (now < camera.retry_at and not at_once):
                continue
            if at_once:
                camera.failures = 0
            log.warning("camera %s sends no frames; reopening it", key)
            camera.job = threading.Thread(
                target=self._reopen, args=(key, camera, self._closing), name=f"camera-{key}"
            )
            camera.job.daemon = True
            camera.job.start()

    def error(self, key: str) -> str | None:
        """Why the last try to open this camera failed."""
        camera = self._cameras.get(key)
        return camera.error if camera is not None else None

    def close(self, timeout_s: float) -> bool:
        """Close them all. False if one could not be closed in time: its thread goes on, and
        ``open`` leaves that camera alone until the thread has ended."""
        self._closing.set()
        failed: list[str] = []
        for key, camera in self._cameras.items():
            camera.job = threading.Thread(
                target=self._close, args=(key, camera.job, failed), name=f"camera-{key}-close"
            )
            camera.job.daemon = True
            camera.job.start()
        end = time.perf_counter() + timeout_s
        for key, camera in self._cameras.items():
            assert camera.job is not None
            camera.job.join(max(0.0, end - time.perf_counter()))
            if camera.job.is_alive():
                log.error("camera %s could not be closed in time", key)
                failed.append(key)
            else:
                camera.job = None
        return not failed

    # ------------------------------------------------------------------ on a camera's own thread

    def _reopen(self, key: str, camera: _Camera, closing: threading.Event) -> None:
        try:
            self._arm.close_extra_camera(key)
        except Exception as exc:  # noqa: BLE001 - an unplugged camera may fail to close
            log.debug("closing camera %s failed: %s", key, exc)
        if closing.is_set():
            return
        try:
            self._arm.open_extra_camera(key)
            self._wait_for_new_frame(key, closing)
            camera.error = None
        except Exception as exc:  # noqa: BLE001
            camera.error = str(exc) or type(exc).__name__

    def _wait_for_new_frame(self, key: str, closing: threading.Event) -> None:
        """An opened but dead device keeps its first frame: wait for one taken after that."""
        opened = time.perf_counter()
        while not closing.is_set():
            now = time.perf_counter()
            age = self._arm.camera_ages().get(key)
            if age is not None and now - age > opened:
                return
            if now - opened > self._verify_s:
                raise TimeoutError("it opened but sends no frames")
            closing.wait(0.02)

    def _close(self, key: str, job: threading.Thread | None, failed: list[str]) -> None:
        if job is not None:
            job.join()  # never close a camera while it is being opened
        try:
            self._arm.close_extra_camera(key)
        except Exception as exc:  # noqa: BLE001
            log.warning("camera %s disconnect failed: %s", key, exc)
            failed.append(key)
