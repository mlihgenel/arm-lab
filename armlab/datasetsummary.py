"""Dataset summary counts and cached background disk-size measurement."""

from __future__ import annotations

import json
import logging
import math
import os
import stat
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from pathlib import Path
from typing import Any

from armlab import oscompat, paths

log = logging.getLogger(__name__)

KNOWN_SOURCES = ("real", "sim", "mock")
RECHECK_AFTER_S = 600.0
_STAMP_ENTRIES = (
    "meta",
    "meta/info.json",
    "meta/armlab.json",
    "meta/robotlab.json",
    "data",
    "videos",
    "images",
)
_CHECK_STOP_EVERY = 64


def _nonneg_int(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return 0
    return value


def _positive_number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(value) or value <= 0:
        return None
    return float(value)


def _needs_attention(row: dict[str, Any]) -> bool:
    if row.get("recording_status") == "in_progress":
        return False
    return bool(
        row.get("linked")
        or row.get("recording_status") in ("incomplete", "invalid")
        or row.get("problems")
        or row.get("timing_problems")
        or row.get("warnings")
    )


def _row_meta(row: dict[str, Any]) -> list[Any]:
    return [
        _nonneg_int(row.get("episodes")),
        _nonneg_int(row.get("frames")),
        row.get("recording_status") if isinstance(row.get("recording_status"), str) else "",
    ]


def _dataset_stamp(path: Path, row_meta: list[Any]) -> list[Any] | None:
    """Fast O(1) version stamp for a dataset folder; None if missing, unreadable, or symlinked."""
    try:
        root_st = os.lstat(path)
    except OSError:
        return None
    if stat.S_ISLNK(root_st.st_mode) or not stat.S_ISDIR(root_st.st_mode):
        return None
    entries: list[list[Any]] = []
    for rel in _STAMP_ENTRIES:
        try:
            st = os.lstat(path / rel)
        except OSError:
            continue
        if stat.S_ISLNK(st.st_mode):
            continue
        entries.append([rel, st.st_size, st.st_mtime_ns, st.st_ino])
    return [root_st.st_dev, root_st.st_ino, root_st.st_mtime_ns, row_meta, entries]


def _measure_dir(path: Path, stop: Callable[[], bool]) -> int | None:
    """Total bytes of regular non-symlink files under ``path``.

    Returns None if ``stop()`` becomes true or the tree changes mid-scan.
    Raises OSError if the root or any subdirectory is missing/unreadable.
    """
    root_st = os.lstat(path)
    if stat.S_ISLNK(root_st.st_mode) or not stat.S_ISDIR(root_st.st_mode):
        raise FileNotFoundError(path)

    total = 0
    seen_dirs: set[tuple[int, int]] = {(root_st.st_dev, root_st.st_ino)}
    dir_states: list[tuple[Path, int, int, int]] = [
        (path, root_st.st_dev, root_st.st_ino, root_st.st_mtime_ns)
    ]
    stack: list[Path] = [path]
    steps = 0

    while stack:
        if stop():
            return None
        current = stack.pop()
        with os.scandir(current) as it:
            for entry in it:
                steps += 1
                if steps % _CHECK_STOP_EVERY == 0 and stop():
                    return None
                try:
                    if entry.is_symlink():
                        continue
                    st = entry.stat(follow_symlinks=False)
                except FileNotFoundError:
                    # A file vanished while scanning: treat as a concurrent change.
                    return None
                if stat.S_ISLNK(st.st_mode):
                    continue
                if stat.S_ISDIR(st.st_mode):
                    sub = Path(entry.path)
                    try:
                        st = os.lstat(sub)  # on Windows a listing has no st_dev and st_ino
                    except FileNotFoundError:
                        return None
                    key = (st.st_dev, st.st_ino)
                    if key not in seen_dirs:
                        seen_dirs.add(key)
                        dir_states.append((sub, st.st_dev, st.st_ino, st.st_mtime_ns))
                        stack.append(sub)
                elif stat.S_ISREG(st.st_mode):
                    total += st.st_size

    if stop():
        return None
    for dir_path, dev, ino, mtime_ns in dir_states:
        if stop():
            return None
        try:
            after = os.lstat(dir_path)
        except OSError:
            return None
        if (after.st_dev, after.st_ino, after.st_mtime_ns) != (dev, ino, mtime_ns):
            return None
    return total


def _read_cache_file(path: Path) -> dict[str, tuple[list[Any], int]]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    loaded: dict[str, tuple[list[Any], int]] = {}
    for key, item in raw.items():
        if (
            isinstance(key, str)
            and isinstance(item, dict)
            and isinstance(item.get("stamp"), list)
            and isinstance(item.get("bytes"), int)
            and not isinstance(item.get("bytes"), bool)
            and item["bytes"] >= 0
        ):
            loaded[key] = (item["stamp"], item["bytes"])
    return loaded


class DatasetSummary:
    """Computes dataset summary counts and measures folder sizes in a background thread."""

    def __init__(
        self,
        *,
        cache_path: Path | None = None,
        recording: Callable[[], str | None] | None = None,
        recheck_after_s: float = RECHECK_AFTER_S,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._cache_path = cache_path or (paths.state_dir() / "dataset-sizes.json")
        self._recording = recording or (lambda: None)
        self._recheck_after_s = max(0.0, float(recheck_after_s))
        self._clock = clock
        self._cond = threading.Condition()
        self._save_lock = threading.Lock()
        now = self._clock()
        self._cache: dict[str, tuple[list[Any], int, float]] = {
            k: (stamp, size, now) for k, (stamp, size) in _read_cache_file(self._cache_path).items()
        }
        self._unreadable: dict[str, tuple[list[Any], float]] = {}
        self._queue: OrderedDict[str, tuple[Path, list[Any], list[Any]]] = OrderedDict()
        self._inflight: tuple[str, list[Any]] | None = None
        self._closed = False
        self._thread: threading.Thread | None = None

    def _is_recording(self) -> bool:
        try:
            return bool(self._recording())
        except Exception:
            return False

    def _should_stop(self) -> bool:
        return self._closed or self._is_recording()

    def close(self) -> None:
        with self._cond:
            self._closed = True
            self._queue.clear()
            self._cond.notify_all()
            thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)

    def summarize(self, rows: list[dict[str, Any]]) -> dict[str, Any]:
        """Return summary metrics immediately; schedule background size scans for uncached sets."""
        attention: list[str] = []
        seen_attention: set[str] = set()
        for row in rows:
            ds_id = row.get("dataset_id")
            if isinstance(ds_id, str) and ds_id and ds_id not in seen_attention:
                if _needs_attention(row):
                    seen_attention.add(ds_id)
                    attention.append(ds_id)

        datasets_count = 0
        episodes_total = 0
        seconds_total = 0.0
        bytes_total = 0
        pending = 0
        by_source = {"real": 0, "sim": 0, "mock": 0, "unknown": 0}
        task_episodes: dict[str, int] = {}
        seen_keys: set[str] = set()
        to_scan: list[tuple[str, Path, list[Any], list[Any]]] = []

        recording_now = self._is_recording()

        for row in rows:
            if row.get("linked"):
                continue
            raw_path = row.get("path")
            path_key = (
                os.path.normcase(raw_path) if isinstance(raw_path, str) and raw_path else None
            )
            dedup_key = path_key or (
                row.get("dataset_id") if isinstance(row.get("dataset_id"), str) else None
            )
            if dedup_key is not None:
                if dedup_key in seen_keys:
                    continue
                seen_keys.add(dedup_key)

            datasets_count += 1
            ep = _nonneg_int(row.get("episodes"))
            episodes_total += ep

            frames = _nonneg_int(row.get("frames"))
            fps = _positive_number(row.get("fps"))
            if frames > 0 and fps is not None:
                seconds_total += frames / fps

            _accumulate_sources(row, ep, by_source)

            task = row.get("task")
            if isinstance(task, str) and (task_text := task.strip()):
                task_episodes[task_text] = task_episodes.get(task_text, 0) + ep

            if not isinstance(raw_path, str) or not raw_path:
                continue
            folder = Path(raw_path)
            meta = _row_meta(row)
            stamp = _dataset_stamp(folder, meta)
            if stamp is None:
                # Folder disappeared or became unreadable/symlinked: do not stay pending.
                continue

            key = str(folder)
            now = self._clock()
            can_scan = not recording_now and row.get("recording_status") != "in_progress"
            with self._cond:
                cached = self._cache.get(key)
                if cached is not None and cached[0] == stamp:
                    bytes_total += cached[1]
                    if can_scan and now - cached[2] >= self._recheck_after_s:
                        to_scan.append((key, folder, meta, stamp))
                    continue
                unreadable = self._unreadable.get(key)
                if unreadable is not None and unreadable[0] == stamp:
                    if can_scan and now - unreadable[1] >= self._recheck_after_s:
                        to_scan.append((key, folder, meta, stamp))
                    continue

            pending += 1
            if can_scan:
                to_scan.append((key, folder, meta, stamp))

        if to_scan:
            self._enqueue(to_scan)

        tasks = [
            {"text": text, "episodes": count}
            for text, count in sorted(task_episodes.items(), key=lambda kv: (-kv[1], kv[0]))
        ]
        return {
            "datasets": datasets_count,
            "episodes": episodes_total,
            "seconds": round(seconds_total, 1),
            "bytes": bytes_total,
            "by_source": by_source,
            "attention": attention,
            "tasks": tasks,
            "pending": pending,
        }

    def _enqueue(self, items: list[tuple[str, Path, list[Any], list[Any]]]) -> None:
        with self._cond:
            if self._closed or self._is_recording():
                return
            added = False
            for key, folder, meta, stamp in items:
                if self._inflight == (key, stamp):
                    continue
                existing = self._queue.get(key)
                if existing is not None and existing[2] == stamp:
                    continue
                self._queue[key] = (folder, meta, stamp)
                added = True
            if added:
                if self._thread is None:
                    self._thread = threading.Thread(
                        target=self._run,
                        name="armlab-dataset-sizes",
                        daemon=True,
                    )
                    self._thread.start()
                self._cond.notify()

    def _run(self) -> None:
        try:
            while True:
                with self._cond:
                    while not self._closed and not self._queue:
                        self._cond.wait()
                    if self._closed:
                        return
                    if self._is_recording():
                        self._queue.clear()
                        continue
                    key, (folder, meta, stamp) = self._queue.popitem(last=False)
                    self._inflight = (key, stamp)

                self._scan_one(key, folder, meta, stamp)
        finally:
            with self._cond:
                self._inflight = None
                if self._thread is threading.current_thread():
                    self._thread = None

    def _scan_one(self, key: str, folder: Path, meta: list[Any], stamp: list[Any]) -> None:
        try:
            size = _measure_dir(folder, self._should_stop)
        except OSError:
            with self._cond:
                if not self._closed and not self._is_recording():
                    self._unreadable[key] = (stamp, self._clock())
                    self._cache.pop(key, None)
                self._inflight = None
            return
        except Exception:
            log.exception("unexpected error measuring dataset size for %s", key)
            with self._cond:
                if not self._closed and not self._is_recording():
                    self._unreadable[key] = (stamp, self._clock())
                self._inflight = None
            return

        if size is None or self._should_stop():
            with self._cond:
                if self._is_recording():
                    self._queue.clear()
                self._inflight = None
            return

        stamp_after = _dataset_stamp(folder, meta)
        if stamp_after != stamp or self._should_stop():
            with self._cond:
                self._inflight = None
            return

        checked_at = self._clock()
        with self._cond:
            self._cache[key] = (stamp, size, checked_at)
            self._unreadable.pop(key, None)
            self._inflight = None
        self._persist(key, stamp, size)

    def _persist(self, key: str, stamp: list[Any], size: int) -> None:
        with self._save_lock:
            try:
                self._cache_path.parent.mkdir(parents=True, exist_ok=True)
                existing = _read_cache_file(self._cache_path)
                existing[key] = (stamp, size)
                payload = {k: {"stamp": s, "bytes": b} for k, (s, b) in existing.items()}
                oscompat.atomic_write_text(
                    self._cache_path,
                    json.dumps(payload),
                    durable=False,
                )
            except OSError as exc:
                log.debug("could not save dataset size cache: %s", exc)


def _accumulate_sources(row: dict[str, Any], episodes: int, by_source: dict[str, int]) -> None:
    if episodes <= 0:
        return
    merged = row.get("merged")
    parts = merged.get("by_source") if isinstance(merged, dict) else None
    if isinstance(parts, dict) and parts:
        local = {"real": 0, "sim": 0, "mock": 0, "unknown": 0}
        counted = 0
        for src, raw_count in parts.items():
            count = _nonneg_int(raw_count)
            if count <= 0:
                continue
            bucket = src if src in KNOWN_SOURCES else "unknown"
            local[bucket] += count
            counted += count
        if counted > episodes:
            by_source["unknown"] += episodes
            return
        for bucket, count in local.items():
            by_source[bucket] += count
        if episodes > counted:
            by_source["unknown"] += episodes - counted
        return

    src = row.get("source")
    bucket = src if src in KNOWN_SOURCES else "unknown"
    by_source[bucket] += episodes
