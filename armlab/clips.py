"""Cut one episode out of a shared video file into a small clip.

The encoding runs in its own low-priority process: the agent's 60 Hz control loop shares
neither the interpreter lock nor the scheduler priority with it. Only one runs at a time: the
cameras of an episode take turns, and another episode stops them. A clip is written under a
temporary name and renamed when it is complete, so a stopped encode is never served.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

from armlab.episodes import EpisodeError, Segment
from armlab.hw.lerobot_compat import INSTALL_HINT

WIDTH = 640  # at most
# A whole picture ("g") every few frames: a browser goes to a moment by decoding from the last one.
OPTIONS = {"crf": "23", "preset": "veryfast", "bf": "0", "g": "10"}
MAX_CACHE_BYTES = 500 * 1024 * 1024
ENCODE_TIMEOUT_S = 120.0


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
        stream = target.add_stream("libx264", round(segment.fps), options=OPTIONS)
        stream.width, stream.height, stream.pix_fmt = width, height, "yuv420p"
        step = 1 / Fraction(round(segment.fps))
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


class _Job:
    def __init__(self, key: str, child: subprocess.Popen) -> None:
        self.key = key
        self.child = child
        self.stopped = False  # by us: not a problem of the video
        self.over = False
        self.error: str | None = None

    def stop(self) -> None:
        self.stopped = True
        self.child.kill()


REPLACED = "Stopped: another episode was chosen."
CLOSED = "The agent is closing."
UNREADABLE = "The video could not be read."


class ClipMaker:
    def __init__(self, cache: Path, max_bytes: int = MAX_CACHE_BYTES) -> None:
        self.cache = cache
        self.max_bytes = max_bytes
        self.waiting = 0  # requests that wait for a running encode
        self._turn = threading.Condition()
        self._running: _Job | None = None
        self._chosen: tuple[str, int] | None = None  # the dataset and episode wanted last
        self._closed = False

    def _key(self, dataset_id: str, segment: Segment) -> str:
        try:
            stat = segment.file.stat()
        except OSError as exc:
            raise EpisodeError("The video file is missing.") from exc
        parts = (dataset_id, segment.file, stat.st_size, stat.st_mtime_ns, segment.start,
                 segment.end, segment.frames, WIDTH)  # fmt: skip
        return hashlib.sha256("\0".join(map(str, parts)).encode()).hexdigest()

    def _command(self, segment: Segment, part: Path) -> list[str]:
        values = (segment.file, part, segment.start, segment.end, segment.frames, segment.fps)
        return [sys.executable, "-m", "armlab.clips", *map(str, values), str(WIDTH)]

    def get(self, dataset_id: str, segment: Segment, *, recording: Callable[[], bool]) -> Path:
        """The episode's clip, made now unless it is cached. Blocks: not for an event loop.
        ``recording`` is asked just before an encode would start."""
        key = self._key(dataset_id, segment)
        out = self.cache / f"{key}.mp4"
        if self._made(out):
            return out
        with self._turn:
            self._choose((dataset_id, segment.episode))
            job = self._my_turn(key, (dataset_id, segment.episode))
            if job is not None:  # somebody else asked for the same clip
                if job.error is not None:
                    raise EpisodeError(job.error)
                return out
            if self._made(out):
                return out
            if recording():
                raise EpisodeError("New video is prepared after the recording is finished.")
            self.cache.mkdir(parents=True, exist_ok=True)
            part = self.cache / f"{key}.{threading.get_ident()}.part"
            job = self._running = _Job(key, self._start(segment, part))
        try:
            self._finish(job, part, out)
        except BaseException as exc:
            job.error = str(exc) if isinstance(exc, EpisodeError) else UNREADABLE
            part.unlink(missing_ok=True)
            raise
        finally:
            with self._turn:
                self._running, job.over = None, True
                self._turn.notify_all()
        return out

    def _made(self, out: Path) -> bool:
        if not out.is_file():
            return False
        with contextlib.suppress(OSError):
            os.utime(out)  # last used: the last to be pruned
        return True

    def _choose(self, episode: tuple[str, int]) -> None:
        if self._closed:
            raise EpisodeError(CLOSED)
        if self._chosen != episode:
            self._chosen = episode
            if self._running is not None:
                self._running.stop()
            self._turn.notify_all()

    def _my_turn(self, key: str, episode: tuple[str, int]) -> _Job | None:
        """Wait until nothing runs. A job that made the same clip meanwhile is the answer."""
        self.waiting += 1
        try:
            while (job := self._running) is not None:
                while not job.over and self._chosen == episode and not self._closed:
                    self._turn.wait()
                if self._closed:
                    raise EpisodeError(CLOSED)
                if self._chosen != episode:
                    raise EpisodeError(REPLACED)
                if job.key == key and job.error != REPLACED:
                    return job
            return None
        finally:
            self.waiting -= 1

    def _start(self, segment: Segment, part: Path) -> subprocess.Popen:
        return subprocess.Popen(
            self._command(segment, part),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            creationflags=getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0),
        )

    def _finish(self, job: _Job, part: Path, out: Path) -> None:
        try:
            said, _ = job.child.communicate(timeout=ENCODE_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            job.child.kill()
            job.child.communicate()
            raise EpisodeError("Preparing the video took too long.") from None
        if job.stopped:
            raise EpisodeError(CLOSED if self._closed else REPLACED)
        if job.child.returncode != 0:
            raise EpisodeError(said.strip() or UNREADABLE)
        os.replace(part, out)
        self._prune(keep=out)

    def close(self) -> None:
        with self._turn:
            self._closed = True
            if self._running is not None:
                self._running.stop()
            self._turn.notify_all()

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
            if path != keep:
                with contextlib.suppress(OSError):
                    path.unlink()
                    total -= size


def main(argv: list[str]) -> int:
    """``python -m armlab.clips SOURCE OUT START END FRAMES FPS WIDTH`` (child of ClipMaker)."""
    source, out, start, end, frames, fps, widest = argv
    if hasattr(os, "nice"):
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
