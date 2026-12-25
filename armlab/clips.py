"""Cut one episode out of a shared video file into a small clip.

The encoding runs in its own low-priority process: the agent's 60 Hz control loop shares
neither the interpreter lock nor the scheduler priority with it. Only one runs at a time. Nobody
waits for it inside a request: who wants a clip asks again until it is there, and a clip nobody
asks for any more gives way to one that is wanted. A clip is written under a temporary name and
renamed when it is complete, so a stopped encode is never served.
"""

from __future__ import annotations

import contextlib
import hashlib
import logging
import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from armlab import oscompat
from armlab.episodes import EpisodeError, Segment
from armlab.hw.lerobot_compat import INSTALL_HINT

WIDTH = 640  # at most
# A whole picture ("g") every few frames: a browser goes to a moment by decoding from the last one.
OPTIONS = {"crf": "23", "preset": "veryfast", "bf": "0", "g": "10"}
MAX_CACHE_BYTES = 500 * 1024 * 1024
ENCODE_TIMEOUT_S = 120.0
FORGOTTEN_S = 5.0  # without a question: nobody wants the clip any more
KEPT_S = 60.0  # a clip asked for in this time stays: its answer may still be on the way
LOOK_S = 0.05  # how often a running encode is looked at
TOLD_S = 60.0  # how long a failure waits for who asked

log = logging.getLogger(__name__)


def encode(segment: Segment, out: Path, widest: int = WIDTH) -> None:
    """Write the episode's frames, and no other frame of the shared file, to ``out``."""
    try:
        import av
    except ImportError as exc:
        raise EpisodeError(f"Video needs LeRobot's packages: {INSTALL_HINT}") from exc
    from fractions import Fraction

    half = 0.5 / segment.fps  # timestamps are compared to within half a frame
    count = 0
    with av.open(str(segment.file)) as source, av.open(str(out), "w", format="mp4") as target:
        video = source.streams.video[0]
        width = max(2, min(widest, video.width) // 2 * 2)
        height = max(2, round(video.height * width / video.width / 2) * 2)
        rate = Fraction(segment.fps).limit_denominator(1001)  # 30, or 30000/1001
        stream = target.add_stream("libx264", rate, options=OPTIONS)
        stream.width, stream.height, stream.pix_fmt = width, height, "yuv420p"
        step = 1 / rate
        source.seek(int(segment.start / video.time_base), stream=video)  # the keyframe before
        for frame in source.decode(video):
            at = float(frame.pts * video.time_base)
            if at < segment.start - half:
                continue
            if at >= segment.end - half:
                break
            small = frame.reformat(width=width, height=height, format="yuv420p")
            small.pts, small.time_base = count, step
            target.mux(stream.encode(small))
            count += 1
        target.mux(stream.encode())
    if count != segment.frames:
        raise EpisodeError(f"The video has {count} frames instead of {segment.frames}.")


CLOSED = "The agent is closing."
RECORDING = "New video is prepared after the recording is finished."
UNREADABLE = "The video could not be read."


@dataclass
class _Want:
    segment: Segment
    asked: float  # when somebody asked last

    def forgotten(self) -> bool:
        return time.monotonic() - self.asked > FORGOTTEN_S


class ClipMaker:
    """``recording`` is asked before and during every encode: none runs beside a recording."""

    def __init__(
        self, cache: Path, recording: Callable[[], bool], max_bytes: int = MAX_CACHE_BYTES
    ) -> None:
        self.cache = cache
        self.max_bytes = max_bytes
        self._recording = recording
        self._changed = threading.Condition()  # guards everything below
        self._wants: dict[str, _Want] = {}  # by key
        self._failed: dict[str, tuple[float, str]] = {}  # not yet told to who asked
        self._child: subprocess.Popen | None = None
        self._thread: threading.Thread | None = None
        self._closed = False

    def ask(self, dataset_id: str, segment: Segment) -> Path | None:
        """The episode's clip, or None while it is being made: ask again. Never waits for an
        encode. A failure is raised once; the next question tries again."""
        key = self._key(dataset_id, segment)
        out = self._out(key)
        recording = self._recording()
        with self._changed:
            if self._closed:
                raise EpisodeError(CLOSED)
            if out.is_file():
                with contextlib.suppress(OSError):
                    os.utime(out)  # last used: the last to be pruned
                return out
            if (failure := self._failed.pop(key, None)) is not None:
                raise EpisodeError(failure[1])
            if recording:
                raise EpisodeError(RECORDING)
            if (want := self._wants.get(key)) is not None:
                want.asked = time.monotonic()
                return None
            self._wants[key] = _Want(segment, time.monotonic())
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name="clips", daemon=True)
                self._thread.start()
            self._changed.notify_all()
            return None

    def close(self) -> None:
        with self._changed:
            self._closed = True
            if self._child is not None:
                self._child.kill()
            self._changed.notify_all()
            thread = self._thread
        if thread is not None:
            thread.join(3)

    def _key(self, dataset_id: str, segment: Segment) -> str:
        try:
            stat = segment.file.stat()
        except OSError as exc:
            raise EpisodeError("The video file is missing.") from exc
        parts = (dataset_id, segment.file, stat.st_size, stat.st_mtime_ns, segment.start,
                 segment.end, segment.frames, segment.fps, WIDTH)  # fmt: skip
        return hashlib.sha256("\0".join(map(str, parts)).encode()).hexdigest()

    def _out(self, key: str) -> Path:
        return self.cache / f"{key}.mp4"

    def _command(self, segment: Segment, part: Path) -> list[str]:
        values = (segment.file, part, segment.start, segment.end, segment.frames, segment.fps)
        return [*oscompat.module_command("armlab.clips"), *map(str, values), str(WIDTH)]

    def _run(self) -> None:
        while (found := self._next()) is not None:
            key, want = found
            failure = None
            try:
                self._make(key, want)
            except EpisodeError as exc:
                failure = str(exc)
            except Exception as exc:  # the thread serves every later clip too
                log.warning("preparing a video failed: %s", exc)
                failure = UNREADABLE
            with self._changed:
                self._wants.pop(key, None)
                now = time.monotonic()
                self._failed = {k: v for k, v in self._failed.items() if now - v[0] < TOLD_S}
                if failure is not None:
                    self._failed[key] = (now, failure)

    def _next(self) -> tuple[str, _Want] | None:
        """Wait for a clip that is wanted, the one asked for last. None when the agent closes."""
        with self._changed:
            while not self._closed:
                self._wants = {k: want for k, want in self._wants.items() if not want.forgotten()}
                if self._wants:
                    return max(self._wants.items(), key=lambda item: item[1].asked)
                self._changed.wait()
            return None

    def _make(self, key: str, want: _Want) -> None:
        """Returns without a clip when it was stopped: the next question asks for it anew."""
        if self._recording():
            return
        self.cache.mkdir(parents=True, exist_ok=True)
        part = self.cache / f"{key}.{os.getpid()}.part"
        child = None
        try:
            with self._changed:
                if self._closed:
                    return
                child = self._child = self._start(want.segment, part)
            if not self._watch(child, key, want):
                return
            said = child.stdout.read()
            if child.returncode != 0:
                raise EpisodeError(said.strip() or UNREADABLE)
            os.replace(part, self._out(key))
            self._prune(keep=self._out(key))
        finally:
            if child is not None:
                child.kill()  # nothing to do when it has ended
                child.wait()
                child.stdout.close()
            with contextlib.suppress(OSError):
                part.unlink(missing_ok=True)
            with self._changed:
                self._child = None

    def _watch(self, child: subprocess.Popen, key: str, want: _Want) -> bool:
        """Whether the encode came to its end. False when it is no longer to run."""
        until = time.monotonic() + ENCODE_TIMEOUT_S
        while child.poll() is None:
            if time.monotonic() > until:
                raise EpisodeError("Preparing the video took too long.")
            if self._recording():
                return False
            with self._changed:
                others = [w for k, w in self._wants.items() if k != key and not w.forgotten()]
                if self._closed or (others and want.forgotten()):
                    return False
            with contextlib.suppress(subprocess.TimeoutExpired):
                child.wait(LOOK_S)
        return not self._closed

    def _start(self, segment: Segment, part: Path) -> subprocess.Popen:
        return subprocess.Popen(
            self._command(segment, part),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            creationflags=getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0),
        )

    def _prune(self, keep: Path) -> None:
        clips, total = [], 0
        for path in self.cache.iterdir():
            with contextlib.suppress(OSError):
                stat = path.stat()
                if path.suffix == ".part":
                    if time.time() - stat.st_mtime > ENCODE_TIMEOUT_S:  # left by a crash
                        path.unlink()
                    continue
                total += stat.st_size
                clips.append((stat.st_mtime, stat.st_size, path))
        for _, size, path in sorted(clips):
            if total <= self.max_bytes:
                break
            if path == keep:
                continue
            # Under the lock: ``ask`` may have given it out since its time was read above.
            with self._changed, contextlib.suppress(OSError):
                if time.time() - path.stat().st_mtime > KEPT_S:
                    path.unlink()
                    total -= size


def main(argv: list[str]) -> int:
    """``python -m armlab.clips SOURCE OUT START END FRAMES FPS WIDTH`` (child of ClipMaker)."""
    source, out, start, end, frames, fps, widest = argv
    if hasattr(os, "nice"):
        with contextlib.suppress(OSError):  # not allowed everywhere: then without it
            os.nice(10)
    try:
        segment = Segment(Path(source), float(start), float(end), int(frames), float(fps))
        encode(segment, Path(out), int(widest))
    except EpisodeError as exc:
        print(exc)
        return 1
    except Exception:  # a damaged file: PyAV raises its own types
        print(UNREADABLE)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
