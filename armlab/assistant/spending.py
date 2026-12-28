"""What the chat of the panel costs. A request is paid for before it is sent, at the most that it
can cost; its answer says what it did cost. When no answer comes, the most stays.

This is arm-lab's own sum from the prices below. What the provider bills is what counts."""

from __future__ import annotations

import json
import logging
import math
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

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


def _is_sum(value: Any) -> bool:
    number = isinstance(value, int | float) and not isinstance(value, bool)
    return number and math.isfinite(value) and value >= 0


class Ledger:
    """One JSON object on each line: ``{t, id, usd}``. A later line with the same id corrects the
    sum, not the time. It is written before the request goes: what cannot be written costs nothing,
    because nothing is asked then (``OSError``)."""

    def __init__(self, file: Path, clock: Callable[[], float] = time.time) -> None:
        self.file, self._clock = file, clock
        self._lock = threading.Lock()
        self._rows: dict[str, tuple[float, float]] = {}  # id: when it was asked, dollars
        try:
            lines = file.read_text(encoding="utf-8", errors="replace").splitlines()
        except FileNotFoundError:
            lines = []
        for line in lines:
            try:
                row = json.loads(line)
                when, name, usd = row["t"], row["id"], row["usd"]
            except (ValueError, TypeError, KeyError, RecursionError):
                continue
            if _is_sum(when) and _is_sum(usd) and isinstance(name, str):
                self._rows[name] = (self._rows.get(name, (when, 0))[0], usd)

    def reserve(self, name: str, usd: float) -> None:
        self._note(name, usd)

    def settle(self, name: str, usd: float) -> None:
        self._note(name, usd)

    def month(self) -> float:
        """Dollars since the first of this month, by the clock of this computer."""
        now = time.localtime(self._clock())[:2]
        with self._lock:
            return sum(usd for t, usd in self._rows.values() if time.localtime(t)[:2] == now)

    def _note(self, name: str, usd: float) -> None:
        if not _is_sum(usd):
            raise ValueError(f"not a sum: {usd}")
        with self._lock:
            when = self._rows.get(name, (self._clock(), 0))[0]
            append_line(self.file, {"t": when, "id": name, "usd": round(usd, 6)})
            self._rows[name] = (when, usd)


def append_line(file: Path, row: dict[str, Any]) -> None:
    """Also after half a line, which a computer that went off leaves behind."""
    file.parent.mkdir(parents=True, exist_ok=True)
    data = (json.dumps(row, ensure_ascii=False) + "\n").encode("utf-8")
    with file.open("a+b") as stream:
        if stream.tell():
            stream.seek(-1, 2)
            if stream.read(1) != b"\n":
                data = b"\n" + data
        stream.write(data)
