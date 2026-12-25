"""The preview pictures of one take, so that the panel can play it before it is saved.

They are the JPEGs that the preview makes anyway (armlab/preview.py), kept in memory only. The
dataset has its own full-size frames."""

from __future__ import annotations

import json
import struct
import threading

MAX_FRAMES = 600
MAX_BYTES = 24 * 2**20  # with the largest preview, 600 pictures would take more


class TakePreview:
    """Collects on the preview thread and is read from a web thread.

    A long take is thinned: when it is full every second picture goes, and from then on only every
    second one is taken. The newest one is kept too, so the end of the take is always there."""

    def __init__(self, max_frames: int = MAX_FRAMES, max_bytes: int = MAX_BYTES) -> None:
        self._max_frames, self._max_bytes = max_frames, max_bytes
        self._lock = threading.Lock()
        self._kept: list[tuple[float, bytes]] = []
        self._last: tuple[float, bytes] | None = None
        self._size = 0  # bytes of the kept ones
        self._seen = 0
        self._every = 1

    def add(self, jpeg: bytes, t: float) -> None:
        """``t``: seconds since the take began."""
        with self._lock:
            self._last = (t, jpeg)
            if self._seen % self._every == 0:
                self._kept.append(self._last)
                self._size += len(jpeg)
            self._seen += 1
            while len(self._kept) > 1 and (
                len(self._kept) > self._max_frames or self._size > self._max_bytes
            ):
                del self._kept[1::2]
                self._size = sum(len(jpeg) for _, jpeg in self._kept)
                self._every *= 2

    def read(self) -> tuple[list[float], list[bytes]]:
        with self._lock:
            found = list(self._kept)
            if self._last is not None and found[-1] is not self._last:
                found.append(self._last)
        return [t for t, _ in found], [jpeg for _, jpeg in found]


def pack(times: list[float], frames: list[bytes]) -> bytes:
    """``{"times": [...]}`` and then each JPEG, every part behind its length
    (4 bytes, big-endian)."""
    head = json.dumps({"times": [round(t, 3) for t in times]}).encode()
    return b"".join(struct.pack(">I", len(part)) + part for part in (head, *frames))
