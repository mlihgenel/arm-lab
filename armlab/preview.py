"""Camera preview (docs/architecture.md, rule 4).

A background thread peeks at the newest camera frame with ``read_latest`` (non-blocking, never
consumes frames, so it cannot starve ``get_observation``), downscales it, JPEG-encodes it off the
control thread and keeps only the latest result. Slow web clients simply skip frames.

Frames are picked by capture timestamp, not by a wall-clock timer: the thread peeks at
``latest_timestamp`` every few milliseconds and encodes a frame once it was captured at least one
``preview.fps`` interval (minus a jitter tolerance) after the previous one. A free-running timer
beats against the camera clock and produces uneven gaps; this does not.

OpenCV is imported lazily: LeRobot and the `sim` and `dev` extras bring it, but it is not a hard
dependency (pip would fight the numpy pin of a Jetson).
"""

from __future__ import annotations

import importlib.util
import logging
import threading
import time
from collections import deque
from collections.abc import Callable
from typing import Literal

import numpy as np

from armlab.hw.base import CameraBackend
from armlab.installation import command

log = logging.getLogger(__name__)

Mode = Literal["off", "low", "normal"]
LOW_FPS = 2.0
MAX_FRAME_AGE_MS = 500
FPS_WINDOW_S = 2.0
IDLE_WAIT_S = 0.5  # off / detached: sleep until woken
POLL_S = 0.005  # how often an active preview looks for a new camera frame
WATCH_GRACE_S = 2.0  # a new viewer may wait this long for its first JPEG
CAP_TOLERANCE_S = 0.01  # a frame may be this early (capture timestamp jitter)


def unavailable() -> str | None:
    """Why no camera picture can be shown on this computer; None when it can."""
    if importlib.util.find_spec("cv2") is not None:
        return None
    how = command("pip install opencv-python-headless", "sim")
    return f"Camera pictures need OpenCV on this computer: {how}"


def encode_jpeg(frame_rgb: np.ndarray, *, width: int | None = None, quality: int = 70) -> bytes:
    import cv2

    img = frame_rgb
    if width and img.shape[1] > width:
        h = round(img.shape[0] * width / img.shape[1])
        img = cv2.resize(img, (width, h), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(
        ".jpg", cv2.cvtColor(img, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, quality]
    )
    if not ok:
        raise RuntimeError("JPEG encoding failed")
    return buf.tobytes()


class PreviewEncoder:
    """Owns one thread; ``latest()`` is safe from any thread (e.g. the MJPEG handler).

    ``fps`` is the upper limit of the normal mode (a slower camera sets the pace); low mode is
    limited to ``LOW_FPS``, or ``fps`` if that is lower.
    """

    def __init__(
        self,
        *,
        width: int = 320,
        quality: int = 70,
        fps: float = 30.0,
        name: str = "armlab-preview",
    ) -> None:
        self._name = name
        self.width = width
        self.quality = quality
        self.normal_fps = fps
        self._mode: Mode = "off"
        self._camera: CameraBackend | None = None
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._listeners: set[Callable[[], None]] = set()
        self._quit = threading.Event()
        self._thread: threading.Thread | None = None
        self._jpeg: bytes | None = None
        self._seq = 0
        self._generation = 0
        self._last_frame_ts: float | None = None
        self._out_stamps: deque[float] = deque()
        self._watch_since = 0.0  # when the first viewer of the moment subscribed
        self.errors = 0
        # Preview thread only: capture time of the last handled frame, reset per generation.
        self._handled_ts: float | None = None
        self._handled_generation = -1

    # ---------------------------------------------------------------- control

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name=self._name, daemon=True)
            self._thread.start()

    def stop(self) -> bool:
        self._quit.set()
        self._wake.set()
        if self._thread is not None and self._thread.ident is not None:
            self._thread.join(2)
        return self._thread is None or not self._thread.is_alive()

    def attach(self, camera: CameraBackend | None) -> None:
        """Point the encoder at a connected camera (None detaches and clears the last frame)."""
        with self._lock:
            self._camera = camera
            self._generation += 1
            self._jpeg = None
            self._last_frame_ts = None
            self._out_stamps.clear()
        self._wake.set()

    def set_mode(self, mode: Mode) -> None:
        with self._lock:
            if mode == self._mode:
                return
            self._mode = mode
            self._generation += 1
            self._out_stamps.clear()
            if mode == "off":
                self._jpeg = None
                self._last_frame_ts = None
        self._wake.set()

    def configure(
        self, *, fps: float | None = None, width: int | None = None, quality: int | None = None
    ) -> None:
        """Change the normal-mode rate limit, JPEG width and/or quality while running."""
        if fps is not None and fps <= 0:
            raise ValueError(f"preview fps must be > 0, got {fps!r}")
        if quality is not None and not 1 <= quality <= 100:
            raise ValueError(f"preview quality must be in [1, 100], got {quality!r}")
        with self._lock:
            changed = False
            if fps is not None and fps != self.normal_fps:
                self.normal_fps = float(fps)
                changed = True
            if width is not None and width != self.width:
                self.width = int(width)
                changed = True
            if quality is not None and quality != self.quality:
                self.quality = int(quality)
                changed = True
            if changed:
                self._generation += 1  # take the next frame right away
                self._out_stamps.clear()
        self._wake.set()

    def subscribe(self, callback: Callable[[], None]) -> Callable[[], None]:
        """Call ``callback`` (on the preview thread) after each new JPEG; returns unsubscribe.

        Lets the MJPEG stream sleep until a frame exists instead of polling for it.
        """
        with self._lock:
            if not self._listeners:
                # The first viewer: take the next frame right away. A later one only joins, so it
                # cannot restart the rate limit or cancel an encode that is under way for another.
                self._generation += 1
                self._watch_since = time.perf_counter()
            self._listeners.add(callback)
        self._wake.set()

        def unsubscribe() -> None:
            with self._lock:
                self._listeners.discard(callback)

        return unsubscribe

    @property
    def mode(self) -> Mode:
        return self._mode

    def watched(self) -> bool:
        """Whether a stream is waiting for frames. Nobody watching means nothing is encoded."""
        with self._lock:
            return bool(self._listeners)

    # ---------------------------------------------------------------- readers

    def latest(self) -> tuple[int, bytes] | None:
        with self._lock:
            if self._jpeg is None or self._stale(time.perf_counter()):
                return None
            return self._seq, self._jpeg

    def _stale(self, now: float) -> bool:
        if not self._active() or self._last_frame_ts is None:
            return True
        return now - self._last_frame_ts > max(MAX_FRAME_AGE_MS / 1000, 2 * self._interval())

    def _prune_outputs(self, now: float) -> None:
        while self._out_stamps and self._out_stamps[0] <= now - FPS_WINDOW_S:
            self._out_stamps.popleft()

    def stats(self) -> tuple[float | None, float | None, bool]:
        """Rolling JPEG output FPS, JPEG source frame age (ms) and preview staleness."""
        return self.status_stats()[:3]

    def status_stats(self) -> tuple[float | None, float | None, bool, bool]:
        """The same measurements and whether a stream is subscribed, from one lock acquisition."""
        with self._lock:
            now = time.perf_counter()
            self._prune_outputs(now)
            watched = bool(self._listeners)
            fps = len(self._out_stamps) / FPS_WINDOW_S if self._active() else None
            ts = self._last_frame_ts
            age = None if ts is None else round(max(0.0, (now - ts) * 1000), 1)
            stale = self._stale(now)
            if stale and watched and now - self._watch_since < WATCH_GRACE_S:
                # The first JPEG of a viewer is still on its way: the panel closes a stream the
                # moment it reads "stale", which would cancel it again and again.
                stale = False
            return fps, age, stale, watched

    # ---------------------------------------------------------------- thread

    def _active(self) -> bool:
        return self._mode != "off" and self._camera is not None

    def _interval(self) -> float:
        """Minimum spacing between encoded frames in the current mode (s)."""
        fps = min(LOW_FPS, self.normal_fps) if self._mode == "low" else self.normal_fps
        return 1.0 / fps

    def _run(self) -> None:
        while not self._quit.is_set():
            try:
                delay = self._tick()
            except Exception:  # noqa: BLE001 - keep the preview thread alive whatever happens
                self.errors += 1
                if self.errors % 50 == 1:
                    log.exception("preview: tick failed")
                delay = IDLE_WAIT_S
            self._wake.wait(delay)
            self._wake.clear()

    def _tick(self) -> float:
        """Encode the newest camera frame if it is due; return how long to sleep."""
        with self._lock:
            cam = self._camera
            active = self._active() and bool(self._listeners)  # JPEGs only for a viewer
            interval = self._interval()
            generation = self._generation
        if generation != self._handled_generation:  # attach / mode change: take the next frame
            self._handled_generation = generation
            self._handled_ts = None
        if not active or cam is None:
            return IDLE_WAIT_S
        ts = cam.latest_timestamp()
        min_gap = interval - min(CAP_TOLERANCE_S, interval / 4)
        if ts is not None and (self._handled_ts is None or ts - self._handled_ts >= min_gap):
            read_ts = self._grab(cam, generation)
            self._handled_ts = ts if read_ts is None else read_ts
        if self._handled_ts is None:
            return POLL_S
        # No frame can be due before one gap has passed since the last one: sleep until then
        # instead of waking 200 times a second (a stalled camera keeps polling every POLL_S).
        until_due = self._handled_ts + min_gap - time.perf_counter()
        return min(IDLE_WAIT_S, max(POLL_S, until_due))

    def _grab(self, cam: CameraBackend, generation: int) -> float | None:
        """Read, encode and publish the newest frame; return its capture time if one was read."""
        with self._lock:
            previous_ts = self._last_frame_ts
        try:
            frame, ts = cam.read_latest(max_age_ms=MAX_FRAME_AGE_MS)
        except (TimeoutError, RuntimeError) as exc:
            self.errors += 1
            if self.errors % 50 == 1:
                log.warning("preview: no fresh frame (%s)", exc)
            return None
        except Exception:  # noqa: BLE001 - camera gone mid-call; keep the thread alive
            self.errors += 1
            log.exception("preview: read failed")
            return None
        if ts == previous_ts:
            return ts  # repeated buffer, no new camera frame to encode
        try:
            with self._lock:
                width, quality = self.width, self.quality
            jpeg = encode_jpeg(frame, width=width, quality=quality)
        except Exception:  # noqa: BLE001 - one bad frame must not kill the preview thread
            self.errors += 1
            if self.errors % 50 == 1:
                log.exception("preview: JPEG encoding failed")
            return ts
        with self._lock:
            now = time.perf_counter()
            if self._generation != generation or (now - ts) * 1000 > MAX_FRAME_AGE_MS:
                return ts  # detached or switched off while encoding
            self._jpeg = jpeg
            self._seq += 1
            self._last_frame_ts = ts
            self._prune_outputs(now)
            self._out_stamps.append(now)
            listeners = list(self._listeners)
        for callback in listeners:
            try:
                callback()
            except Exception:  # noqa: BLE001 - a closing stream must not hurt the encoder
                log.debug("preview listener failed", exc_info=True)
        return ts
