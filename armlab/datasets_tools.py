"""Keeping recorded datasets readable: flush saved episodes to disk, check a closed dataset,
repair after a crash.

``persist`` runs after every saved episode (``recording.LeRobotDatasetBackend``). ``repair``
brings a dataset left behind by a crash, a power cut or a failed save back to a state LeRobot can
load: it keeps the longest run of complete episodes from episode 0 and *moves* everything else
into ``<dataset>/.repair-trash/``. Nothing is deleted.

pyarrow, av and LeRobot are imported inside the functions: the agent runs without them (mock).
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from armlab import oscompat
from armlab.hw import lerobot_compat

log = logging.getLogger(__name__)

INFO = "meta/info.json"
INFO_COPY = "meta/armlab-info.json"  # LeRobot rewrites info.json in place: keep a whole one
STATS = "meta/stats.json"
SIDECAR = "meta/armlab.json"
OLD_SIDECARS = ("meta/robotlab.json",)  # recorded before the project was renamed
TRASH = ".repair-trash"


# ---------------------------------------------------------------- durability


def persist(path: Path, *, since: float) -> None:
    """Flush what the last save wrote (files changed after ``since``) to the disk."""
    folders: set[Path] = set()
    for top in ("data", "videos", "meta"):
        for file in (path / top).rglob("*"):
            if file.is_file() and file.stat().st_mtime >= since - 2.0:
                oscompat.flush_to_disk(file)
                folders.update(p for p in file.parents if p == path or path in p.parents)
    for folder in folders:
        oscompat.flush_to_disk(folder)
    oscompat.atomic_write_text(path / INFO_COPY, (path / INFO).read_text(encoding="utf-8"))


# ---------------------------------------------------------------- repair


@dataclass
class RepairReport:
    path: Path
    # "ok": nothing to do · "repaired" · "empty": no complete episode, nothing was changed ·
    # "manual": damage in the middle, nothing was changed
    status: str
    kept: int = 0
    lost: int = 0  # episodes that meta/info.json counted but that are not complete
    moved: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def usable(self) -> bool:
        return self.status in ("ok", "repaired")


def _read_json(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _read_table(path: Path) -> Any:
    """A whole parquet file, or None if it is missing or has no footer."""
    import pyarrow.parquet as pq

    try:
        return pq.ParquetFile(path).read()
    except Exception as exc:  # noqa: BLE001 - pyarrow raises several types for a broken file
        log.debug("unreadable %s: %s", path, exc)
        return None


def _video_frames(path: Path) -> int:
    """Frames in a video file (0 if it cannot be opened), counted without decoding."""
    import av

    try:
        with av.open(str(path)) as container:
            stream = container.streams.video[0]
            return sum(1 for packet in container.demux(stream) if packet.size)
    except Exception as exc:  # noqa: BLE001
        log.debug("unreadable %s: %s", path, exc)
        return 0


class _Files:
    """The files an episode row points at, each read once."""

    def __init__(self, root: Path, info: dict) -> None:
        self.root = root
        self.info = info
        self.video_keys = [
            k for k, v in info.get("features", {}).items() if v.get("dtype") == "video"
        ]
        self._data: dict[Path, dict[int, int]] = {}
        self._video: dict[Path, int] = {}

    def data_path(self, row: dict) -> Path:
        return self.root / self.info["data_path"].format(
            chunk_index=row["data/chunk_index"], file_index=row["data/file_index"]
        )

    def video_path(self, row: dict, key: str) -> Path:
        return self.root / self.info["video_path"].format(
            video_key=key,
            chunk_index=row[f"videos/{key}/chunk_index"],
            file_index=row[f"videos/{key}/file_index"],
        )

    def video_frames(self, video: Path) -> int:
        if video not in self._video:
            self._video[video] = _video_frames(video)
        return self._video[video]

    def complete(self, row: dict) -> bool:
        data = self.data_path(row)
        if data not in self._data:
            table = _read_table(data)
            counts: dict[int, int] = {}
            for episode in table.column("episode_index").to_pylist() if table is not None else []:
                counts[episode] = counts.get(episode, 0) + 1
            self._data[data] = counts
        if self._data[data].get(row["episode_index"]) != row["length"]:
            return False
        for key in self.video_keys:
            if row.get(f"videos/{key}/file_index") is None:
                return False
            frames = self.video_frames(self.video_path(row, key))
            if frames < round(row[f"videos/{key}/to_timestamp"] * self.info["fps"]):
                return False
        return True


def _read_sidecar(path: Path) -> dict | None:
    """Our metadata: the current file, else the one an older version wrote (written back as the
    current one, so a repaired dataset is complete for every reader)."""
    for name in (SIDECAR, *OLD_SIDECARS):
        data = _read_json(path / name)
        if data is not None:
            return data
    return None


def _aggregate_stats(rows: list[dict]) -> Any:
    """meta/stats.json for these episodes, computed from the statistics stored per episode."""
    import numpy as np
    from lerobot.datasets.compute_stats import aggregate_stats

    per_episode = []
    for row in rows:
        stats: dict[str, dict[str, Any]] = {}
        for column, value in row.items():
            if column.startswith("stats/"):
                _, feature, name = column.split("/")
                stats.setdefault(feature, {})[name] = np.array(value)
        per_episode.append(stats)
    return {
        feature: {name: value.tolist() for name, value in stats.items()}
        for feature, stats in aggregate_stats(per_episode).items()
    }


def _behind_link(root: Path, file: Path) -> bool:
    """Whether the file, or a folder between it and the dataset, is a symbolic link."""
    return any(p.is_symlink() for p in (file, *file.parents) if p != root and root in p.parents)


def repair(path: Path, *, dry_run: bool = False) -> RepairReport:
    """Make a dataset left by a crash loadable again. Never run it on a dataset being recorded."""
    path = Path(path)
    linked = [d for d in ("meta", "data", "videos", "images", TRASH) if (path / d).is_symlink()]
    if linked:  # repair moves and rewrites files; never follow a link out of the dataset
        return RepairReport(
            path, "manual", notes=[f"{', '.join(linked)} is a symbolic link; nothing was changed"]
        )
    info = _read_json(path / INFO)
    notes: list[str] = []
    if info is None:
        info = _read_json(path / INFO_COPY)
        if info is None:
            return RepairReport(path, "manual", notes=[f"{INFO} is missing or unreadable"])
        notes.append(f"{INFO} was unreadable; used the copy from the last saved episode")
        info_damaged = True
    else:
        info_damaged = False

    # Episode rows, in file order. A file without a footer has no rows.
    tables: dict[Path, Any] = {
        f: _read_table(f) for f in sorted(path.glob("meta/episodes/chunk-*/file-*.parquet"))
    }
    rows = [row for table in tables.values() if table is not None for row in table.to_pylist()]
    files = _Files(path, info)
    kept: list[dict] = []
    for row in rows:
        if row.get("episode_index") != len(kept) or not files.complete(row):
            break
        kept.append(row)
    later = [r for r in rows[len(kept) :] if r.get("episode_index", 0) > len(kept)]
    if any(files.complete(r) for r in later):
        notes.append(
            f"episode {len(kept)} is damaged but later episodes are complete; repairing "
            "would drop them, so nothing was changed"
        )
        return RepairReport(path, "manual", kept=len(kept), notes=notes)
    total = int(info.get("total_episodes", 0))
    lost = max(0, total - len(kept))
    if not kept:
        notes.append("no complete episode: nothing was changed")
        return RepairReport(path, "empty", lost=lost, notes=notes)

    # What the kept episodes use; every other data, metadata or video file goes to the trash.
    used = {files.data_path(r) for r in kept}
    used |= {files.video_path(r, k) for r in kept for k in files.video_keys}
    rewrite: list[tuple[Path, Any]] = []  # files that mix kept and dropped episodes
    for file, table in tables.items():
        episodes = [] if table is None else table.column("episode_index").to_pylist()
        keep = sum(1 for e in episodes if e < len(kept))
        if keep:
            used.add(file)
            if keep < len(episodes):
                rewrite.append((file, table.filter([e < len(kept) for e in episodes])))
    for file in [f for f in used if f.parent.parent == path / "data"]:
        table = _read_table(file)
        mask = [e < len(kept) for e in table.column("episode_index").to_pylist()]
        if not all(mask):
            rewrite.append((file, table.filter(mask)))
    unused = [
        f
        for pattern in ("data/*/*.parquet", "meta/episodes/*/*.parquet", "videos/*/*/*.mp4")
        for f in sorted(path.glob(pattern))
        if f not in used
    ]
    # Frames of an episode that was never saved, and the streaming encoder's
    # uniquely owned temporary folders (a crash can leave one empty before av.open).
    leftovers = [
        folder
        for folder in sorted(path.glob("images")) + sorted(path.glob("tmp*"))
        if (folder.name.startswith("tmp-armlab-stream-") and folder.is_dir())
        or any(f.is_file() for f in folder.rglob("*"))  # LeRobot leaves other empty ones behind
    ]

    for file in [*unused, *leftovers, *(f for f, _ in rewrite)]:
        if _behind_link(path, file):
            return RepairReport(
                path,
                "manual",
                notes=[f"{file.relative_to(path)} is behind a symbolic link; nothing was changed"],
            )

    changed = bool(unused or leftovers or rewrite or info_damaged or total != len(kept))
    sidecar = _read_sidecar(path)
    unfinished = sidecar is not None and sidecar.get("recording_status") != "complete"
    if sidecar is not None and sidecar.get("recording_status") == "repaired" and not changed:
        unfinished = False
    report = RepairReport(
        path,
        "repaired" if changed or unfinished else "ok",
        kept=len(kept),
        lost=lost,
        moved=[f.relative_to(path).as_posix() for f in unused + leftovers],
        notes=notes,
    )
    if dry_run or report.status == "ok":
        return report

    trash = path / TRASH / f"{datetime.now():%Y%m%d-%H%M%S}-{time.monotonic_ns() % 1000:03d}"

    def to_trash(file: Path, *, copy: bool = False) -> None:
        target = trash / file.relative_to(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        if copy:
            shutil.copy2(file, target)
            oscompat.flush_to_disk(target)  # the only other copy of what is rewritten next
            oscompat.flush_to_disk(target.parent)  # and where it is listed
        else:
            shutil.move(str(file), str(target))

    if changed:
        for name in (INFO, STATS):  # the originals, to undo by hand
            if (path / name).is_file():
                to_trash(path / name, copy=True)
    for file in unused + leftovers:
        to_trash(file)
    for file, table in rewrite:
        import pyarrow.parquet as pq

        to_trash(file, copy=True)
        # Never rewrite in place: a power cut or a full disk in the middle would leave a half
        # file where the episodes of the other rows were.
        temporary = file.with_name(f".{file.name}.{os.getpid()}.{threading.get_ident()}.repair-tmp")
        try:
            pq.write_table(table, temporary, compression="snappy")
            oscompat.flush_to_disk(temporary)
            oscompat.replace(temporary, file)
        finally:
            temporary.unlink(missing_ok=True)
        oscompat.flush_to_disk(file.parent)

    if changed:
        info["total_episodes"] = len(kept)
        info["total_frames"] = sum(r["length"] for r in kept)
        info["splits"] = {"train": f"0:{len(kept)}"}
        for key, default in (
            ("data_files_size_in_mb", lerobot_compat.DEFAULT_DATA_FILE_MB),
            ("video_files_size_in_mb", lerobot_compat.DEFAULT_VIDEO_FILE_MB),
        ):
            if info.get(key, default) < 1:  # a crash in the middle of a save
                info[key] = default
        oscompat.atomic_write_text(path / INFO, json.dumps(info, indent=4, ensure_ascii=False))
        if total != len(kept) or info_damaged or _read_json(path / STATS) is None:
            try:
                stats = _aggregate_stats(kept)
            except ImportError:
                report.notes.append(f"LeRobot is not installed: {STATS} may include lost episodes")
            else:
                oscompat.atomic_write_text(path / STATS, json.dumps(stats, indent=4))

    if sidecar is not None:
        sidecar["recording_status"] = "repaired"
        sidecar["episodes_saved"] = len(kept)
        if "episodes" in sidecar:
            sidecar["episodes"] = [e for e in sidecar["episodes"] if e["index"] < len(kept)]
        sidecar.pop("validation", None)  # described the files before the repair
        if lost or rewrite:  # the content changed: earlier uploads describe another dataset
            for stale in ("hub", "transfers"):
                sidecar.pop(stale, None)
        sidecar["repair"] = {
            "at": datetime.now().isoformat(timespec="seconds"),
            "kept": len(kept),
            "lost": lost,
            "moved": report.moved,
        }
        oscompat.atomic_write_text(
            path / SIDECAR, json.dumps(sidecar, indent=2, ensure_ascii=False)
        )
    return report


# ---------------------------------------------------------------- validation


@dataclass
class ValidationReport:
    path: Path
    episodes: int = 0
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def validate(path: Path, *, save: bool = True) -> ValidationReport:
    """Check that a closed dataset is consistent: counters, joint data and every video's frames.

    The result is stored in the sidecar (``save``), where the dataset list reads it.
    """
    path = Path(path)
    report = ValidationReport(path)
    info = _read_json(path / INFO)
    if info is None:
        report.problems.append(f"{INFO} is missing or unreadable")
        return report
    rows: list[dict] = []
    for file in sorted(path.glob("meta/episodes/chunk-*/file-*.parquet")):
        table = _read_table(file)
        if table is None:
            report.problems.append(f"{file.relative_to(path).as_posix()} is unreadable")
        else:
            rows += table.to_pylist()
    report.episodes = len(rows)
    sidecar = _read_sidecar(path)

    if [r.get("episode_index") for r in rows] != list(range(len(rows))):
        report.problems.append("episode numbers are not consecutive")
    if info.get("total_episodes") != len(rows):
        report.problems.append(
            f"info.json counts {info.get('total_episodes')} episodes, {len(rows)} are stored"
        )
    if info.get("total_frames") != sum(r["length"] for r in rows):
        report.problems.append("info.json counts a different number of frames")
    if sidecar and sidecar.get("episodes_saved") not in (None, len(rows)):
        report.problems.append(
            f"the recording saved {sidecar['episodes_saved']} episodes, {len(rows)} are stored"
        )

    files = _Files(path, info)
    video_rows: dict[Path, float] = {}  # video file -> frames its episodes need
    for row in rows:
        if not files.complete(row):
            report.problems.append(f"episode {row['episode_index']}: data or video is missing")
        for key in files.video_keys:
            if row.get(f"videos/{key}/file_index") is not None:
                video = files.video_path(row, key)
                video_rows[video] = video_rows.get(video, 0) + row["length"]
    for video, needed in video_rows.items():
        frames = files.video_frames(video)
        if frames > needed + 1:  # e.g. frames of a discarded take
            report.problems.append(
                f"{video.relative_to(path).as_posix()} has {frames} frames, expected {needed:.0f}"
            )
    for file in sorted(path.glob("data/*/*.parquet")):
        problem = _bad_numbers(file)
        if problem:
            report.problems.append(f"{file.relative_to(path).as_posix()}: {problem}")

    from armlab import episodechecks

    report.warnings = episodechecks.warnings(episodechecks.read(path))
    if save and sidecar is not None:
        sidecar["validation"] = {
            "ok": report.ok,
            "problems": report.problems,
            "warnings": report.warnings,
            "checked_at": datetime.now().isoformat(timespec="seconds"),
        }
        oscompat.atomic_write_text(
            path / SIDECAR, json.dumps(sidecar, indent=2, ensure_ascii=False)
        )
    return report


def _bad_numbers(file: Path) -> str | None:
    import numpy as np

    table = _read_table(file)
    if table is None:
        return "unreadable"
    for column in ("action", "observation.state"):
        if column in table.column_names:
            values = np.array(table.column(column).to_pylist(), dtype=float)
            if not np.isfinite(values).all():
                return f"{column} contains NaN or infinity"
    return None
