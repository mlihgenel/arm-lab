"""What the chat of the panel costs. A request is paid for before it is sent, at the most that it
can cost; its answer says what it did cost. When no answer comes, the most stays.

This is arm-lab's own sum from the prices below. What the provider bills is what counts."""

from __future__ import annotations

import contextlib
import json
import logging
import math
import os
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from armlab.jobs import _file_lock

log = logging.getLogger(__name__)

PRICES_AS_OF = "2026-12"


class UnknownModel(ValueError):
    pass


@dataclass(frozen=True)
class Price:
    """Dollars for a million tokens."""

    input: float
    cache_read: float
    cache_write: float  # kept for 5 minutes
    output: float


PRICES = {
    "claude-opus-5-6": Price(4.0, 0.20, 5.0, 20.0),
    "claude-sonnet-5-6": Price(2.0, 0.10, 2.5, 10.0),
}


def price(model: str) -> Price:
    try:
        return PRICES[model]
    except KeyError:
        raise UnknownModel(f"The price of {model} is not known to this arm-lab.") from None


def cost(model: str, usage: Mapping[str, int]) -> float:
    each = price(model)
    return sum(getattr(each, kind) * usage[kind] for kind in each.__dataclass_fields__) / 1e6


def is_sum(value: Any) -> bool:
    if not isinstance(value, int | float) or isinstance(value, bool):
        return False
    try:
        return 0 <= value <= 1e12  # more is no true sum, and no time either
    except OverflowError:
        return False


def _whole(usd: float) -> float:
    """Up to the next millionth, as it is written: many small sums must not hide under the limit.
    (A sum that is one already stays: 0.1 * 1e6 is not exactly 100000.)"""
    return math.ceil(round(usd * 1e6, 3)) / 1e6


class Ledger:
    """One JSON object on each line: ``{t, id, usd}``. A later line with the same id corrects the
    sum, not the time. Two agents of a computer may share the file: what the other one wrote is
    read before anything is allowed. OSError when it cannot be written."""

    def __init__(self, file: Path, clock: Callable[[], float] = time.time) -> None:
        self.file, self._clock = file, clock
        self._lock = threading.Lock()
        self._rows: dict[str, tuple[float, float]] = {}  # id: when it was asked, dollars
        self._at_least: dict[str, float] = {}  # true sums that could not be written
        self._read_to = 0
        self._catch_up()

    def allow(self, name: str, usd: float, limit: float) -> bool:
        """Put the most that a request can cost aside. False: the month would pass ``limit``."""
        if not is_sum(usd):
            raise ValueError("not a sum")
        usd = _whole(usd)
        with self._alone():
            if self.month() + usd > limit:
                return False
            self._note(name, usd)
        return True

    def settle(self, name: str, usd: float) -> None:
        """What it did cost."""
        if not is_sum(usd):
            raise ValueError("not a sum")
        usd = _whole(usd)
        try:
            with self._alone():
                self._note(name, usd)
        except OSError:  # then the larger one counts, as long as this agent runs
            with self._lock:
                self._at_least[name] = max(self._at_least.get(name, 0), usd)
                self._raise()
            raise

    def take_back(self, name: str) -> None:
        """It was allowed and then did not go. Nothing is written when it was not allowed."""
        if name in self._rows:
            self.settle(name, 0)

    def month(self) -> float:
        """Dollars since the first of this month, by the clock of this computer. It waits for
        nothing: the panel asks while something is written."""
        now = time.localtime(self._clock())[:2]
        return sum(usd for t, usd in list(self._rows.values()) if time.localtime(t)[:2] == now)

    # ------------------------------------------------------------------ inside

    @contextlib.contextmanager
    def _alone(self) -> Iterator[None]:
        with self._lock, _file_lock(self.file.with_suffix(".lock")):
            self._catch_up()
            yield

    def _note(self, name: str, usd: float) -> None:
        when = self._rows.get(name, (self._clock(), 0))[0]
        append_line(self.file, {"t": when, "id": name, "usd": usd})
        self._rows[name] = (when, usd)
        self._at_least.pop(name, None)

    def _raise(self) -> None:
        """What could not be written counts, whatever the file says."""
        for name, usd in self._at_least.items():
            when, noted = self._rows.get(name, (self._clock(), 0))
            self._rows[name] = (when, max(noted, usd))

    def _catch_up(self) -> None:
        try:
            with self.file.open("rb") as stream:
                if stream.seek(0, 2) < self._read_to:  # somebody made a new one
                    self._read_to = 0
                stream.seek(self._read_to)
                data = stream.read()
        except FileNotFoundError:
            return
        self._read_to += data.rfind(b"\n") + 1  # half a line may still become a whole one
        for line in data.splitlines():
            try:
                row = json.loads(line)
                when, name, usd = row["t"], row["id"], row["usd"]
            except (ValueError, TypeError, KeyError, RecursionError):
                continue
            if is_sum(when) and is_sum(usd) and isinstance(name, str):
                self._rows[name] = (self._rows.get(name, (when, 0))[0], usd)
        self._raise()


def append_line(file: Path, row: dict[str, Any]) -> None:
    """Also after half a line, which a computer that went off leaves behind. When it returns, the
    line is on the disk."""
    file.parent.mkdir(parents=True, exist_ok=True)
    data = (json.dumps(row, ensure_ascii=False) + "\n").encode("utf-8")
    with file.open("a+b") as stream:
        if stream.tell():
            stream.seek(-1, 2)
            if stream.read(1) != b"\n":
                data = b"\n" + data
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
