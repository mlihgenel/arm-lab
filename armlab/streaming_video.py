"""Bounded, fail-fast RAM-to-H.264 encoder for LeRobot's streaming writer interface.

One recording thread owns the public lifecycle. Persistent camera threads alone
open, encode, close and remove their temporary videos. The control thread copies
RGB frames into bounded queues; it never waits for a codec or disk operation.
"""

from __future__ import annotations

import logging
import math
import shutil
import tempfile
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Any

import numpy as np

from armlab import oscompat

log = logging.getLogger(__name__)

MAX_QUEUE_FRAMES = 30
FRAME_MEMORY_BUDGET = 64 * 1024 * 1024
FINISH_TIMEOUT_S = 30.0
CLOSE_TIMEOUT_S = 5.0
CANCEL_TIMEOUT_S = 5.0
_POLL_S = 0.05

VideoResult = tuple[Path, dict[str, np.ndarray]]


class StreamingEncodeError(RuntimeError):
    """A recording must be discarded; messages are safe to display in the panel."""


@dataclass
class _Episode:
    cancelled: threading.Event = field(default_factory=threading.Event)
    cancelled_at: float | None = None
    error: str | None = None
    finishing: bool = False
    lock: threading.Lock = field(default_factory=threading.Lock)

    def cancel(self, error: str | None = None) -> None:
        with self.lock:
            if error is not None and self.error is None:
                self.error = error
            if not self.cancelled.is_set():
                self.cancelled_at = time.monotonic()
                self.cancelled.set()


@dataclass
class _CameraJob:
    episode: _Episode
    accepted: int = 0
    done: threading.Event = field(default_factory=threading.Event)
    path: Path | None = None
    result: VideoResult | None = None


def _queue_capacity(shapes: dict[str, tuple[int, int, int]]) -> int:
    # Reserve a frame in the encoder and a producer-side copy per camera, including
    # when a cancelled generation is still closing while a new one is queuing frames.
    frame_bytes = sum(math.prod(shape) for shape in shapes.values())
    capacity = min(MAX_QUEUE_FRAMES, FRAME_MEMORY_BUDGET // frame_bytes - 2)
    if capacity < 1:
        raise StreamingEncodeError("Streaming encoder memory budget exceeded")
    return capacity


class _ImageHistogram:
    def __init__(self) -> None:
        self.bins = np.zeros((3, 256), dtype=np.uint64)
        self.count = 0

    def update(self, image: np.ndarray) -> None:
        # Same spatial sampling as LeRobot's auto_downsample_height_width, on HWC.
        largest = max(image.shape[:2])
        stride = largest // 150 if largest >= 300 else 1
        sampled = image[::stride, ::stride]
        for channel in range(3):
            counts = np.bincount(sampled[:, :, channel].ravel(), minlength=256)
            self.bins[channel] += counts.astype(np.uint64)
        self.count += 1

    def statistics(self) -> dict[str, np.ndarray]:
        values = np.arange(256, dtype=np.float64)
        cumulative = self.bins.cumsum(axis=1)
        sizes = cumulative[:, -1]
        means = (self.bins @ values) / sizes
        variance = (self.bins @ (values**2)) / sizes - means**2
        result = {
            "min": np.argmax(self.bins > 0, axis=1),
            "max": 255 - np.argmax(self.bins[:, ::-1] > 0, axis=1),
            "mean": means,
            "std": np.sqrt(np.maximum(0, variance)),
            "count": np.array([self.count]),
        }
        # Linear interpolation of order statistics (numpy's default quantile rule).
        for quantile in (1, 10, 50, 90, 99):
            positions = (sizes - 1) * (quantile / 100)
            estimates = []
            for channel, position in enumerate(positions):
                lower = math.floor(position)
                upper = math.ceil(position)
                left = np.searchsorted(cumulative[channel], lower, side="right")
                right = np.searchsorted(cumulative[channel], upper, side="right")
                estimates.append(left + (right - left) * (position - lower))
            result[f"q{quantile:02d}"] = np.array(estimates)
        return result


def _write_frame(container: Any, stream: Any, image: np.ndarray, index: int, fps: int) -> None:
    import av

    frame = av.VideoFrame.from_ndarray(image, format="rgb24")
    frame.pts = index
    frame.time_base = Fraction(1, fps)
    for packet in stream.encode(frame):
        container.mux(packet)


def _flush_video(container: Any, stream: Any) -> None:
    for packet in stream.encode():
        container.mux(packet)


def _verify_video(path: Path, fps: int, count: int) -> None:
    """Check the closed MP4 without decoding the RGB frames again."""
    import av

    with av.open(str(path)) as container:
        stream = container.streams.video[0]
        time_base = stream.time_base
        if (
            stream.codec_context.name != "h264"
            or stream.codec_context.pix_fmt != "yuv420p"
            or stream.average_rate != fps
            or stream.start_time != 0
            or stream.duration is None
            or time_base is None
            or abs(stream.duration * time_base - Fraction(count, fps)) > time_base
            or stream.frames not in (0, count)
        ):
            raise StreamingEncodeError("Streaming video frame count or timing mismatch")
        # H.264 may emit packets out of presentation order. Validate their timestamps
        # in units of frames, and detect a missing or repeated frame, without RGB decode.
        seen = set()
        for packet in container.demux(stream):
            if packet.size == 0:
                continue
            if packet.pts is None:
                raise StreamingEncodeError("Streaming video frame timestamp missing")
            timestamp = packet.pts * time_base
            index = round(timestamp * fps)
            if (
                index in seen
                or not 0 <= index < count
                or abs(timestamp - Fraction(index, fps)) > time_base
            ):
                raise StreamingEncodeError("Streaming video frame count or timing mismatch")
            seen.add(index)
        if len(seen) != count:
            raise StreamingEncodeError("Streaming video frame count or timing mismatch")


class _CameraWorker:
    """One lifetime thread and one bounded deque, shared across all takes of a camera."""

    def __init__(
        self,
        shape: tuple[int, int, int],
        capacity: int,
        fps: int,
        options: dict[str, str],
        root: Path,
    ) -> None:
        self.shape = shape
        self.capacity = capacity
        self.fps = fps
        self.options = options
        self.root = root
        self._condition = threading.Condition()
        self._frames: deque[np.ndarray] = deque()
        self._job: _CameraJob | None = None
        self._busy: _CameraJob | None = None
        self._closing = False
        self.cleanup_failed = False
        self.thread = threading.Thread(target=self._run, name="armlab-stream-video", daemon=True)

    def ensure_available(self) -> None:
        with self._condition:
            busy = self._busy
            cancelled_at = busy.episode.cancelled_at if busy is not None else None
            if (
                self._closing
                or self.cleanup_failed
                or not self.thread.is_alive()
                or (
                    cancelled_at is not None and time.monotonic() - cancelled_at >= CANCEL_TIMEOUT_S
                )
            ):
                raise StreamingEncodeError("Streaming encoder unavailable")

    def start_job(self, job: _CameraJob) -> None:
        with self._condition:
            # Old queued frames belong to a cancelled generation. Only the in-flight
            # frame can still be owned by its worker. No new thread or directory here.
            self._frames.clear()
            self._job = job
            self._condition.notify()

    def feed(self, job: _CameraJob, image: np.ndarray) -> None:
        if (
            not isinstance(image, np.ndarray)
            or image.shape != self.shape
            or image.dtype != np.uint8
        ):
            raise StreamingEncodeError("Invalid streaming RGB frame")
        with self._condition:
            if len(self._frames) >= self.capacity:
                raise StreamingEncodeError("Streaming encoder queue full")
        # Single producer; the queue can only shrink while copying outside the lock.
        owned = image.copy(order="C")
        with self._condition:
            if self._job is not job or job.episode.cancelled.is_set():
                raise StreamingEncodeError("Streaming episode cancelled")
            self._frames.append(owned)
            job.accepted += 1
            self._condition.notify()

    def wake(self) -> None:
        with self._condition:
            self._condition.notify()

    def stop(self) -> None:
        with self._condition:
            self._closing = True
            self._condition.notify()

    def _next_frame(self, job: _CameraJob) -> np.ndarray | None:
        with self._condition:
            while (
                not self._closing
                and self._job is job
                and not job.episode.cancelled.is_set()
                and not self._frames
                and not job.episode.finishing
            ):
                self._condition.wait(_POLL_S)
            if self._closing or self._job is not job or job.episode.cancelled.is_set():
                return None
            return self._frames.popleft() if self._frames else None

    def _encode(self, job: _CameraJob) -> None:
        import av

        if job.episode.cancelled.is_set():
            return
        job.path = (
            Path(tempfile.mkdtemp(prefix="tmp-armlab-stream-", dir=self.root)) / "episode.mp4"
        )
        histogram = _ImageHistogram()
        count = 0
        with av.open(str(job.path), "w") as container:
            stream = container.add_stream("h264", self.fps, options=self.options)
            stream.height, stream.width = self.shape[:2]
            stream.pix_fmt = "yuv420p"
            stream.time_base = Fraction(1, self.fps)
            while (image := self._next_frame(job)) is not None:
                _write_frame(container, stream, image, count, self.fps)
                histogram.update(image)
                count += 1
                del image
            if job.episode.cancelled.is_set() or self._closing:
                return
            _flush_video(container, stream)
        if job.episode.cancelled.is_set():
            return
        if count != job.accepted or count == 0:
            raise StreamingEncodeError("Streaming video frame count mismatch")
        _verify_video(job.path, self.fps, count)
        job.result = (job.path, histogram.statistics())

    def _remove_temp(self, job: _CameraJob | None) -> None:
        if job is None or job.path is None:
            return
        try:
            shutil.rmtree(job.path.parent)
        except FileNotFoundError:
            # LeRobot moves a successful video and removes its temporary parent.
            pass
        except OSError:
            log.exception("could not clean up streaming video")
            self.cleanup_failed = True
            job.episode.cancel("Streaming encoder cleanup failed")

    def _run(self) -> None:
        oscompat.lower_current_thread_priority()
        previous = None
        try:
            while True:
                with self._condition:
                    while (
                        not self._closing
                        and self._job is previous
                        and (previous is None or not previous.episode.cancelled.is_set())
                    ):
                        self._condition.wait(_POLL_S)
                    job = self._job
                    if job is not None and job.episode.cancelled.is_set():
                        self._frames.clear()
                        self._job = job = None
                    closing = self._closing
                self._remove_temp(previous)
                previous = None
                with self._condition:
                    self._busy = job
                if closing:
                    return
                previous = job
                if job is None:
                    continue
                try:
                    if self.cleanup_failed:
                        raise StreamingEncodeError("Streaming encoder cleanup failed")
                    self._encode(job)
                except StreamingEncodeError as exc:
                    log.exception("streaming video verification failed")
                    job.episode.cancel(str(exc))
                except Exception:
                    log.exception("streaming video encoder failed")
                    job.episode.cancel("Streaming encoder failed")
                finally:
                    job.done.set()
        finally:
            self._remove_temp(previous)
            with self._condition:
                self._frames.clear()
                self._job = self._busy = None


class EpisodeVideoEncoder:
    """LeRobot-compatible RGB video encoder with a strict bounded-memory queue.

    ``prepare_finish`` runs before dataset save to verify every camera against the
    buffer size. ``finish_episode`` returns raw RGB statistics and closed MP4s for
    LeRobot to move. Cancellation only signals workers; close waits with a deadline.
    """

    def __init__(
        self,
        fps: int,
        video_shapes: dict[str, tuple[int, int, int]],
        x264_options: dict[str, str],
        root: Path,
    ) -> None:
        if fps <= 0 or not video_shapes:
            raise StreamingEncodeError("Invalid streaming recording configuration")
        for shape in video_shapes.values():
            if len(shape) != 3 or shape[2] != 3 or any(n <= 0 or n % 2 for n in shape[:2]):
                raise StreamingEncodeError("Invalid streaming RGB dimensions")
        capacity = _queue_capacity(video_shapes)
        self._root = Path(root)
        self.started_at = 0.0
        self._episode: _Episode | None = None
        self._jobs: dict[str, _CameraJob] = {}
        self._prepared: dict[str, VideoResult] | None = None
        self._closed = False
        options = {**x264_options, "g": "2", "crf": "30"}
        self._workers = {
            key: _CameraWorker(shape, capacity, fps, options, self._root)
            for key, shape in video_shapes.items()
        }
        try:
            for worker in self._workers.values():
                worker.thread.start()
        except RuntimeError as exc:
            self.close()
            log.exception("could not start streaming encoder threads")
            raise StreamingEncodeError("Could not start streaming encoder") from exc

    def start_episode(
        self, video_keys: list[str], temp_dir: Path, depth_video_keys: list[str] | None = None
    ) -> None:
        if self._closed or self._episode is not None:
            raise StreamingEncodeError("Streaming encoder unavailable")
        if (
            set(video_keys) != set(self._workers)
            or depth_video_keys
            or Path(temp_dir) != self._root
        ):
            raise StreamingEncodeError("Invalid streaming camera configuration")
        for worker in self._workers.values():
            worker.ensure_available()
        self.started_at = time.time()
        self._episode = episode = _Episode()
        self._jobs = {key: _CameraJob(episode) for key in self._workers}
        self._prepared = None
        for key, worker in self._workers.items():
            worker.start_job(self._jobs[key])

    def _active_episode(self) -> _Episode:
        episode = self._episode
        if episode is None:
            raise StreamingEncodeError("No active streaming episode")
        if episode.error is not None:
            raise StreamingEncodeError(episode.error)
        if episode.cancelled.is_set():
            raise StreamingEncodeError("Streaming episode cancelled")
        if any(not worker.thread.is_alive() for worker in self._workers.values()):
            self._fail("Streaming encoder failed")
        return episode

    def _fail(self, message: str) -> None:
        if self._episode is not None:
            self._episode.cancel(message)
            message = self._episode.error or message
        self._wake_workers()
        raise StreamingEncodeError(message)

    def _wake_workers(self) -> None:
        for worker in self._workers.values():
            worker.wake()

    def feed_frame(self, video_key: str, image: np.ndarray) -> None:
        episode = self._active_episode()
        if episode.finishing or video_key not in self._jobs:
            self._fail("Invalid streaming frame sequence")
        try:
            self._workers[video_key].feed(self._jobs[video_key], image)
        except StreamingEncodeError as exc:
            self._fail(str(exc))
        except MemoryError:
            self._fail("Streaming encoder memory exhausted")

    def prepare_finish(self, expected_frames: int) -> None:
        episode = self._active_episode()
        if expected_frames <= 0 or any(
            job.accepted != expected_frames for job in self._jobs.values()
        ):
            self._fail("Streaming video frame count mismatch")
        if self._prepared is not None:
            return
        episode.finishing = True
        self._wake_workers()
        deadline = time.monotonic() + FINISH_TIMEOUT_S
        results = {}
        for key, job in self._jobs.items():
            while not job.done.is_set():
                self._active_episode()
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self._fail("Streaming encoder finish timed out")
                job.done.wait(min(remaining, _POLL_S))
            self._active_episode()
            if job.result is None:
                self._fail("Streaming encoder failed")
            results[key] = job.result
        self._prepared = results

    def finish_episode(self) -> dict[str, VideoResult]:
        self._active_episode()
        if self._prepared is None:
            self.prepare_finish(next(iter(self._jobs.values())).accepted)
        assert self._prepared is not None
        results = self._prepared
        self._episode = None
        self._jobs = {}
        self._prepared = None
        return results

    def cancel_episode(self) -> None:
        if self._episode is None:
            return
        self._episode.cancel()
        self._episode = None
        self._jobs = {}
        self._prepared = None
        self._wake_workers()

    @property
    def released(self) -> bool:
        """Whether all container owners have exited, so repair is safe to run."""
        return all(not worker.thread.is_alive() for worker in self._workers.values())

    def close(self) -> None:
        self._closed = True
        self.cancel_episode()
        for worker in self._workers.values():
            worker.stop()
        deadline = time.monotonic() + CLOSE_TIMEOUT_S
        for worker in self._workers.values():
            if worker.thread.is_alive():
                worker.thread.join(max(0.0, deadline - time.monotonic()))
        if not self.released:
            raise StreamingEncodeError("Streaming encoder close timed out")
        if any(worker.cleanup_failed for worker in self._workers.values()):
            raise StreamingEncodeError("Streaming encoder cleanup failed")
