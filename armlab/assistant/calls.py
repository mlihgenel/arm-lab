"""Which AI app asked for what: how often it may, and a list that the panel shows."""

from __future__ import annotations

import json
import logging
import math
import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable
from pathlib import Path
from typing import Any

from armlab import oscompat
from armlab.assistant.keys import Key, is_time

log = logging.getLogger(__name__)

AT_ONCE = 4  # calls of one key
PER_MINUTE = 60
NOTE_LENGTH = 200


class Limits:
    """Of each key. The event loop owns this."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._running: defaultdict[str, int] = defaultdict(int)
        self._begun: defaultdict[str, deque[float]] = defaultdict(deque)

    def enter(self, key_id: str) -> str | None:
        """None: go on, and ``leave`` afterwards. Otherwise why not."""
        now, begun = self._clock(), self._begun[key_id]
        while begun and now - begun[0] >= 60:
            begun.popleft()
        if self._running[key_id] >= AT_ONCE:
            return f"{AT_ONCE} calls of this key are still running. Wait until one has ended."
        if len(begun) >= PER_MINUTE:
            return f"Too many calls. Wait {math.ceil(60 - (now - begun[0]))} seconds."
        begun.append(now)
        self._running[key_id] += 1
        return None

    def leave(self, key_id: str) -> None:
        self._running[key_id] -= 1


def _is_call(row: Any) -> bool:
    return (
        isinstance(row, dict)
        and row.keys() == {"t", "id", "key", "tool", "ok", "note"}
        and is_time(row["t"])
        and isinstance(row["ok"], bool)
        and all(isinstance(row[name], str) for name in ("id", "key", "tool", "note"))
    )


class CallLog:
    """The newest calls, one JSON object on each line. What was asked is not kept, only the tool
    and a few words about the answer. A log that cannot be written does not stop a call."""

    def __init__(self, file: Path, keep: int = 200, largest: int = 256 * 1024) -> None:
        self.file, self._largest = file, largest
        self._lock = threading.Lock()
        self._rows: deque[dict[str, Any]] = deque(maxlen=keep)
        self._newest: dict[str, dict[str, Any]] = {}  # of each key
        try:
            lines = file.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            lines = []
        for line in lines:
            try:
                row = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if _is_call(row):
                self._rows.append(row)
                self._newest[row["id"]] = row

    def add(self, key: Key, tool: str, ok: bool, note: str) -> None:
        row = {
            "t": time.time(),
            "id": key.id,
            "key": key.name,
            "tool": tool[:80],
            "ok": ok,
            "note": note[:NOTE_LENGTH],
        }
        with self._lock:
            self._rows.append(row)
            self._newest[key.id] = row
            try:
                self._keep(row)
            except OSError as exc:
                log.warning("a call of an AI app could not be noted: %s", exc)

    def _keep(self, row: dict[str, Any]) -> None:
        self.file.parent.mkdir(parents=True, exist_ok=True)
        with self.file.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row) + "\n")
            size = stream.tell()
        if size > self._largest:
            older = [row for row in self._newest.values() if row["t"] < self._rows[0]["t"]]
            text = "".join(json.dumps(kept) + "\n" for kept in (*older, *self._rows))
            oscompat.atomic_write_text(self.file, text, durable=False)

    def recent(self) -> list[dict[str, Any]]:
        """Newest first, without the ids of the keys."""
        with self._lock:
            rows = list(self._rows)
        return [{k: v for k, v in row.items() if k != "id"} for row in reversed(rows)]

    def last_used(self, key_id: str) -> float | None:
        with self._lock:
            row = self._newest.get(key_id)
        return row and row["t"]
