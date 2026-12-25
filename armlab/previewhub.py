"""Live pictures of the cameras after the first one.

Each camera that somebody looks at has a ``PreviewEncoder`` with a thread of its own, so a camera
that is slow or silent cannot hold up the others, and a camera that nobody looks at costs nothing.
The primary camera keeps the worker's own encoder: the panel at ``/`` and the preview of a take use
that one."""

from __future__ import annotations

import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from armlab.hw.base import CameraBackend
from armlab.preview import Mode, PreviewEncoder


@dataclass(frozen=True, eq=False)
class _Viewer:
    width: int
    fps: int


class PreviewHub:
    """Safe from any thread, and no method waits for a camera (``stop`` does, for a moment).

    ``width`` and ``fps`` are the limits; below them the most demanding viewer decides."""

    def __init__(self, *, width: int, quality: int, fps: float) -> None:
        self._width = width
        self._fps = fps
        self._quality = quality
        self._mode: Mode = "off"
        self._cameras: dict[str, CameraBackend] = {}
        self._encoders: dict[str, PreviewEncoder] = {}
        self._viewers: dict[str, set[_Viewer]] = {}
        self._stopped = False
        self._lock = threading.Lock()

    def attach(self, cameras: Mapping[str, CameraBackend]) -> None:
        """The cameras that are connected now. ``{}`` lets go of them; the viewers stay."""
        with self._lock:
            self._cameras = dict(cameras)
            for key, encoder in self._encoders.items():
                encoder.attach(self._cameras.get(key))

    def set_mode(self, mode: Mode) -> None:
        with self._lock:
            self._mode = mode
            for encoder in self._encoders.values():
                encoder.set_mode(mode)

    def configure(self, *, width: int, fps: float, quality: int | None = None) -> None:
        with self._lock:
            self._width, self._fps = width, fps
            if quality is not None:
                self._quality = quality
            for key, encoder in self._encoders.items():
                if self._viewers.get(key):
                    self._fit(key)
                elif quality is not None:
                    encoder.configure(quality=self._quality)

    def subscribe(
        self, camera: str, *, width: int, fps: int, callback: Callable[[], None]
    ) -> Callable[[], None]:
        """Run ``callback`` after every new JPEG of this camera, on its preview thread. Returns
        unsubscribe."""
        viewer = _Viewer(width, fps)
        with self._lock:
            if self._stopped:
                return lambda: None
            encoder = self._encoders.get(camera)
            if encoder is None:
                encoder = self._encoders[camera] = PreviewEncoder(
                    quality=self._quality, name=f"armlab-preview-{camera}"
                )
                encoder.set_mode(self._mode)
                encoder.attach(self._cameras.get(camera))
                encoder.start()
            self._viewers.setdefault(camera, set()).add(viewer)
            self._fit(camera)
            # Its own function each time: the encoder keeps equal callbacks only once.
            leave = encoder.subscribe(lambda: callback())

        def unsubscribe() -> None:
            with self._lock:
                leave()
                self._viewers[camera].discard(viewer)
                self._fit(camera)

        return unsubscribe

    def latest(self, camera: str) -> tuple[int, bytes] | None:
        """(sequence number, JPEG) of the newest picture, or None."""
        with self._lock:
            encoder = self._encoders.get(camera)
        return None if encoder is None else encoder.latest()

    def fps(self, camera: str) -> float | None:
        """Pictures per second that viewers get; None while nobody looks."""
        with self._lock:
            encoder = self._encoders.get(camera)
        if encoder is None:
            return None
        fps, _, _, watched = encoder.status_stats()
        return fps if watched else None

    def stop(self) -> bool:
        """False if a thread is still inside a camera."""
        with self._lock:
            self._stopped = True
            encoders = list(self._encoders.values())
        return all([encoder.stop() for encoder in encoders])

    def _fit(self, camera: str) -> None:
        if viewers := self._viewers.get(camera):
            self._encoders[camera].configure(
                width=min(self._width, max(v.width for v in viewers)),
                fps=min(self._fps, max(v.fps for v in viewers)),
                quality=self._quality,
            )
