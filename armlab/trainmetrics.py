"""Read ACT loss history from LeRobot progress bars and keep it across panel sessions."""

from __future__ import annotations

import json
import math
import re
from collections.abc import Iterable, Iterator
from datetime import datetime, timezone
from pathlib import Path
from typing import TypedDict

from armlab import oscompat, paths
from armlab.jobs import _file_lock


class Point(TypedDict):
    step: int
    time: float
    loss: float | None
    l1: float | None
    lr: float | None


MORE_KEYS = ("grad", "epoch", "rate", "data_s", "step_s", "mem_gb")


class More(TypedDict):
    step: int
    grad: float | None
    epoch: float | None
    rate: float | None
    data_s: float | None
    step_s: float | None
    mem_gb: float | None


_BAR = re.compile(r"Training:[^\r\n]*?\|\s*(\d{1,12})/(\d{1,12})\s*\[")
_BEHIND = 50  # steps between the bar and the loss after it; far more than was ever seen
_STAMP = re.compile(r"INFO\s+(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\b")


def _label(step: int) -> str:
    """Match LeRobot's format_big_number with zero decimal places."""
    value = float(step)
    for suffix in ("", "K", "M", "B", "T", "Q"):
        if value < 1000:
            return f"{value:.0f}{suffix}"
        value /= 1000
    return str(value)


def _number(text: str | None) -> float | None:
    if text is None:
        return None
    value = float(text)
    return value if math.isfinite(value) else None


def _opt_number(text: str | None) -> float | None:
    if not text:
        return None
    try:
        value = float(text)
    except (ValueError, OverflowError):
        return None
    return value if math.isfinite(value) else None


def _iter_rows(
    lines: Iterable[str], *, steps: int, base_step: int = 0, log_freq: int
) -> Iterator[tuple[int, float, dict[str, str]]]:
    """Match LeRobot log lines to exact training steps. Shared by ``parse`` and ``parse_more``."""
    if log_freq <= 0:
        raise ValueError("log_freq must be positive")
    for line in lines:
        for redraw in line.splitlines():
            if " loss:" not in redraw:
                continue
            stamp = _STAMP.search(redraw)
            if not stamp:
                continue
            bar = _BAR.search(redraw, 0, stamp.start())
            if not bar and "Training:" in redraw[: stamp.start()]:
                continue  # one that is damaged
            if not bar and not re.match(r"\s+\S*ot_train\.py:\d+\s+step:", redraw[stamp.end() :]):
                continue  # only the LeRobot trainer's own lines count without a bar
            if bar:
                done, total = map(int, bar.groups())
                if total != steps - base_step or not 0 < done <= total:
                    continue
            fields = dict(
                word.split(":", 1) for word in redraw[stamp.end() :].split() if ":" in word
            )
            label = fields.get("step", "")
            # The bar is relative, and a few steps behind: it is not redrawn at each one.
            seen = base_step + done if bar else None
            if label.isascii() and label.isdigit() and len(label) < 4:
                step = int(label)  # exact below a thousand
                if step % log_freq or step <= base_step:
                    continue
                if seen is not None and not 0 <= step - seen < max(log_freq, _BEHIND):
                    continue
            elif seen is None:
                continue
            else:
                step = ((seen + log_freq - 1) // log_freq) * log_freq
            if step > steps or label != _label(step) or "loss" not in fields:
                continue
            try:
                when = datetime.fromisoformat(stamp[1]).replace(tzinfo=timezone.utc)
                timestamp = when.timestamp()
            except (ValueError, OverflowError, OSError):
                continue
            yield step, timestamp, fields


def parse(lines: Iterable[str], *, steps: int, base_step: int = 0, log_freq: int) -> list[Point]:
    """The losses. A step from a thousand on is printed rounded: the bar on the same line, never
    one from a previous line, tells which it was. The bar is drawn about once a second at most, so
    smaller steps, which are exact, count without one."""
    points: list[Point] = []
    for step, timestamp, fields in _iter_rows(
        lines, steps=steps, base_step=base_step, log_freq=log_freq
    ):
        try:
            points.append(
                Point(
                    step=step,
                    time=timestamp,
                    loss=_number(fields["loss"]),
                    l1=_number(fields.get("l1_loss")),
                    lr=_number(fields.get("lr")),
                )
            )
        except (ValueError, OverflowError):
            continue
    return merge([], points)


def parse_more(
    lines: Iterable[str], *, steps: int, base_step: int = 0, log_freq: int
) -> list[More]:
    """Extra per-step metrics from LeRobot 0.7+ log lines, matched to steps with the same rule as
    ``parse()``. A missing or damaged number becomes None without dropping the step."""
    rows = [
        More(
            step=step,
            grad=_opt_number(fields.get("grdn")),
            epoch=_opt_number(fields.get("epch")),
            rate=_opt_number(fields.get("smp/s")),
            data_s=_opt_number(fields.get("data_s")),
            step_s=_opt_number(fields.get("step_s")),
            mem_gb=_opt_number(fields.get("mem_gb")),
        )
        for step, _timestamp, fields in _iter_rows(
            lines, steps=steps, base_step=base_step, log_freq=log_freq
        )
    ]
    return merge_more([], rows)


def last_step(lines: Iterable[str], *, steps: int, base_step: int = 0) -> int | None:
    """Furthest valid progress bar, including redraws without a loss."""
    return max(
        (
            base_step + int(done)
            for line in lines
            for done, total in _BAR.findall(line)
            if int(total) == steps - base_step and int(done) <= int(total)
        ),
        default=None,
    )


def merge(old: list[Point], new: list[Point]) -> list[Point]:
    by_step: dict[int, Point] = {}
    for group in (old, new):
        for point in group:
            by_step.setdefault(point["step"], point)
    return [by_step[step] for step in sorted(by_step)]


def merge_more(old: list[More], new: list[More]) -> list[More]:
    by_step: dict[int, More] = {}
    for group in (old, new):
        for row in group:
            prev = by_step.get(row["step"])
            if prev is None:
                by_step[row["step"]] = row
            elif any(prev[k] is None and row[k] is not None for k in MORE_KEYS):
                by_step[row["step"]] = More(
                    step=prev["step"],
                    grad=prev["grad"] if prev["grad"] is not None else row["grad"],
                    epoch=prev["epoch"] if prev["epoch"] is not None else row["epoch"],
                    rate=prev["rate"] if prev["rate"] is not None else row["rate"],
                    data_s=prev["data_s"] if prev["data_s"] is not None else row["data_s"],
                    step_s=prev["step_s"] if prev["step_s"] is not None else row["step_s"],
                    mem_gb=prev["mem_gb"] if prev["mem_gb"] is not None else row["mem_gb"],
                )
    return [by_step[step] for step in sorted(by_step)]


def has_gap(points: list[Point], *, base_step: int = 0, log_freq: int) -> bool:
    if log_freq <= 0:
        raise ValueError("log_freq must be positive")
    first = (base_step // log_freq + 1) * log_freq
    return not points or any(p["step"] != first + i * log_freq for i, p in enumerate(points))


def thin(points: list[Point], limit: int = 500) -> tuple[list[Point], int]:
    """At most ``limit`` points, evenly chosen, and one more wherever a loss that was not a number
    would be left out between two that are: a line must not pass over it."""
    if limit < 2:
        raise ValueError("limit must leave room for both endpoints")
    if len(points) <= limit:
        return points, 1
    stride = math.ceil((len(points) - 1) / (limit - 1))
    chosen = [*range(0, len(points) - 1, stride), len(points) - 1]
    kept: list[Point] = []
    for at, following in zip(chosen, [*chosen[1:], None], strict=True):
        kept.append(points[at])
        if following is None or points[at]["loss"] is None or points[following]["loss"] is None:
            continue
        kept.extend([p for p in points[at + 1 : following] if p["loss"] is None][:1])
    return kept, stride


def seconds_left(points: list[Point], steps: int) -> float | None:
    if not points:
        return None
    last = points[-1]
    remaining = steps - last["step"]
    if remaining <= 0:
        return 0.0
    first = points[-10:][0]
    elapsed = last["time"] - first["time"]
    advanced = last["step"] - first["step"]
    if elapsed <= 0 or advanced <= 0:
        return None
    return remaining * elapsed / advanced


def _valid(point: object) -> bool:
    if not isinstance(point, dict) or point.keys() != Point.__annotations__.keys():
        return False
    if type(point["step"]) is not int or point["step"] <= 0:
        return False
    for key in ("time", "loss", "l1", "lr"):
        value = point[key]
        if value is None and key != "time":
            continue
        if type(value) not in (int, float) or not math.isfinite(value):
            return False
    return 0 < point["time"] < 1e11  # seconds since 1970


def _valid_more(row: object) -> bool:
    if not isinstance(row, dict) or row.keys() != More.__annotations__.keys():
        return False
    if type(row["step"]) is not int or row["step"] <= 0:
        return False
    for key in MORE_KEYS:
        value = row[key]
        if value is None:
            continue
        if type(value) not in (int, float) or not math.isfinite(value):
            return False
    return True


class MetricsStore:
    """One atomic history file per run, separate from the training records."""

    def __init__(self, folder: Path | None = None) -> None:
        self.folder = folder or paths.state_dir() / "training" / "metrics"

    def _file(self, run_id: str) -> Path:
        if not isinstance(run_id, str) or not re.fullmatch(r"[0-9a-f]{12}", run_id):
            raise KeyError(run_id)
        return self.folder / f"{run_id}.json"

    def _more_file(self, run_id: str) -> Path:
        return self._file(run_id).with_suffix(".more.json")

    def load(self, run_id: str) -> list[Point]:
        try:
            data = json.loads(self._file(run_id).read_text(encoding="utf-8"))
            if isinstance(data, list) and all(_valid(p) for p in data):
                return merge([], data)
        except (FileNotFoundError, ValueError, RecursionError, OverflowError):
            pass
        return []

    def add(self, run_id: str, points: list[Point]) -> list[Point]:
        path = self._file(run_id)
        with _file_lock(self.folder / ".write"):
            old = self.load(run_id)
            combined = merge(old, points)
            if combined != old:
                oscompat.atomic_write_text(path, json.dumps(combined, allow_nan=False))
            return combined

    def load_more(self, run_id: str) -> list[More]:
        try:
            data = json.loads(self._more_file(run_id).read_text(encoding="utf-8"))
            if isinstance(data, list) and all(_valid_more(row) for row in data):
                return merge_more([], data)
        except (FileNotFoundError, ValueError, RecursionError, OverflowError):
            pass
        return []

    def add_more(self, run_id: str, rows: list[More]) -> list[More]:
        path = self._more_file(run_id)
        with _file_lock(self.folder / ".write"):
            old = self.load_more(run_id)
            combined = merge_more(old, rows)
            if combined != old:
                oscompat.atomic_write_text(path, json.dumps(combined, allow_nan=False))
            return combined
