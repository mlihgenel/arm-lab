"""Read selected frames in a low-priority child without writing images to disk."""

from __future__ import annotations

import base64
import contextlib
import json
import os
import subprocess
import sys
import threading
import time
from collections import deque
from collections.abc import Callable
from fractions import Fraction
from pathlib import Path

from armlab import clips, oscompat
from armlab.episodes import EpisodeError, Segment
from armlab.hw.lerobot_compat import INSTALL_HINT

LONGEST = 512
MOST = 8
WAIT_S = 120
READ_S = 30
RECORDING = "Pictures are taken from a recording after the recording that runs now is finished."


def moments(frames: int, count: int) -> list[int]:
    count = min(frames, count)
    if count <= 0:
        return []
    if count == 1:
        return [frames - 1]
    return [round(i * (frames - 1) / (count - 1)) for i in range(count)]


def read(segment: Segment, at: list[int]) -> list[bytes]:
    try:
        import av
    except ImportError as exc:
        raise EpisodeError(f"Video needs LeRobot's packages: {INSTALL_HINT}") from exc

    pictures = []
    half = 0.5 / segment.fps
    with av.open(str(segment.file)) as source:
        video = source.streams.video[0]
        video.thread_count = 1
        source.seek(int(segment.start / video.time_base), stream=video)
        wanted = iter(at)
        index = next(wanted, None)
        for frame in source.decode(video):
            seconds = float(frame.pts * video.time_base)
            if seconds < segment.start - half:
                continue
            if seconds >= segment.end - half or index is None:
                break
            target = segment.start + index / segment.fps
            if seconds < target - half:
                continue
            if seconds >= target + half:
                raise EpisodeError(clips.UNREADABLE)
            scale = min(1, LONGEST / max(frame.width, frame.height))
            small = frame.reformat(
                width=max(1, round(frame.width * scale)),
                height=max(1, round(frame.height * scale)),
                format="yuvj444p",
            )
            encoder = av.CodecContext.create("mjpeg", "w")
            encoder.width, encoder.height, encoder.pix_fmt = (
                small.width,
                small.height,
                small.format.name,
            )
            encoder.time_base = Fraction(1, 30)
            small.pts = 0
            pictures.append(
                b"".join(bytes(p) for p in encoder.encode(small) + encoder.encode(None))
            )
            index = next(wanted, None)
    if len(pictures) != len(at):
        raise EpisodeError(clips.UNREADABLE)
    return pictures


class Stills:
    def __init__(self, recording: Callable[[], bool]) -> None:
        self._recording = recording
        self._changed = threading.Condition()
        self._waiting: deque[object] = deque()
        self._closed = False
        self._child: subprocess.Popen | None = None

    def _start(self, segment: Segment, at: list[int]) -> subprocess.Popen:
        args = (
            segment.file,
            segment.start,
            segment.end,
            segment.frames,
            segment.fps,
            json.dumps(at),
        )
        return subprocess.Popen(
            [*oscompat.module_command("armlab.stills"), *map(str, args)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0),
        )

    def _check(self) -> None:
        if self._closed:
            raise EpisodeError(clips.CLOSED)
        if self._recording():
            raise EpisodeError(RECORDING)

    def take(self, segment: Segment, count: int) -> list[tuple[float, bytes]]:
        at = moments(segment.frames, min(count, MOST))
        ticket = object()
        deadline = time.monotonic() + WAIT_S
        with self._changed:
            self._waiting.append(ticket)
            try:
                while True:
                    self._check()
                    left = deadline - time.monotonic()
                    if left <= 0:
                        raise EpisodeError(
                            "Other pictures are still being prepared. Ask again in a moment."
                        )
                    if self._child is None and self._waiting[0] is ticket:
                        break
                    self._changed.wait(min(left, clips.LOOK_S))
                try:
                    child = self._child = self._start(segment, at)
                except OSError:
                    raise EpisodeError(clips.UNREADABLE) from None
            finally:
                self._waiting.remove(ticket)
                self._changed.notify_all()
        try:
            until = time.monotonic() + READ_S
            while True:
                self._check()
                if time.monotonic() >= until:
                    raise EpisodeError("Preparing the pictures took too long.")
                try:
                    output, _ = child.communicate(timeout=clips.LOOK_S)
                    break
                except subprocess.TimeoutExpired:
                    continue
            self._check()
            if child.returncode:
                raise EpisodeError(
                    output.decode("utf-8", errors="replace").strip() or clips.UNREADABLE
                )
            try:
                pictures = [base64.b64decode(p, validate=True) for p in json.loads(output)]
            except (TypeError, ValueError):
                raise EpisodeError(clips.UNREADABLE) from None
            if len(pictures) != len(at):
                raise EpisodeError(clips.UNREADABLE)
            return [(i / segment.fps, picture) for i, picture in zip(at, pictures, strict=True)]
        finally:
            child.kill()
            child.wait()
            if child.stdout is not None:
                child.stdout.close()
            with self._changed:
                self._child = None
                self._changed.notify_all()

    def close(self) -> None:
        with self._changed:
            self._closed = True
            self._changed.notify_all()
            if self._child is not None:
                self._child.kill()


def main() -> int:
    if hasattr(os, "nice"):
        with contextlib.suppress(OSError):
            os.nice(10)
    file, start, end, frames, fps, at = sys.argv[1:]
    try:
        segment = Segment(Path(file), float(start), float(end), int(frames), float(fps))
        print(
            json.dumps([base64.b64encode(p).decode("ascii") for p in read(segment, json.loads(at))])
        )
    except EpisodeError as exc:
        print(exc)
        return 1
    except Exception:
        print(clips.UNREADABLE)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
