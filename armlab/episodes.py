"""Read one recorded dataset's episodes (LeRobot v3.0). Nothing here writes to it.

A video file holds several episodes one after the other, so an episode is a time range in a
file, never a file of its own. Everything read here may have been edited by hand or damaged:
a problem is reported as an :class:`EpisodeError` whose text is safe to show in the panel.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from armlab.episodechecks import GRIPPER
from armlab.hw.lerobot_compat import INSTALL_HINT
from armlab.recording import OLD_SIDECARS, SIDECAR, read_sidecar
from armlab.replay import origin

MAX_POINTS = 600  # per joint graph
PAGE = 200
# More than any recording has, and little enough to be read beside the control loop.
MAX_EPISODES = 100_000
MAX_FRAMES = 200_000  # an hour at 50 Hz
MAX_FILE_BYTES = 16 * 1024 * 1024  # of info.json
MAX_TABLE_BYTES = (
    64 * 1024 * 1024
)  # of all episode tables together, and of one episode's joint values
MAX_DATA_BYTES = 512 * 1024 * 1024  # of the joint values in one file, which holds many episodes
BATCH = 256  # rows of an episode table read at once
VIDEO_PREFIX = "observation.images."
OUTSIDE = "The dataset names a file that cannot be used."
DAMAGED_TABLE = "The episode table is damaged. Run a dataset repair."
COLUMN = re.compile(r"episode_index|length|tasks|(data|videos)/.*")
# What LeRobot's own templates use. A format width could ask for gigabytes.
FIELD = re.compile(r"\{(chunk_index|file_index|video_key)(:0?\dd)?\}")


class EpisodeError(Exception):
    """Why this dataset or episode cannot be shown."""


@dataclass(frozen=True)
class Segment:
    """One episode's part of a shared video file, in seconds on that file's timeline."""

    file: Path
    start: float
    end: float
    frames: int
    fps: float
    episode: int = 0


def _parquet():
    try:
        import pyarrow.parquet
    except ImportError as exc:
        raise EpisodeError(f"Viewing episodes needs LeRobot's packages: {INSTALL_HINT}") from exc
    return pyarrow.parquet


def _inside(root: Path, name: str | Path) -> Path:
    """A file of the dataset. A downloaded one could hold a link to somewhere else."""
    try:
        base = root.resolve()
        path = (base / name).resolve()
        if path.is_relative_to(base):
            return path
    except (OSError, ValueError, RuntimeError) as exc:  # RuntimeError: a link to itself
        raise EpisodeError(OUTSIDE) from exc
    raise EpisodeError(OUTSIDE)


def _info(root: Path) -> dict[str, Any]:
    try:
        file = _inside(root, "meta/info.json")
        if file.stat().st_size > MAX_FILE_BYTES:
            raise ValueError
        info = json.loads(file.read_text(encoding="utf-8"))
        if info.get("robot_type") == "mock":
            raise EpisodeError("Recorded with the mock arm: there is no video and no joint data.")
        version, fps = str(info["codebase_version"]), info["fps"]
        if isinstance(fps, bool) or not isinstance(fps, int | float):
            raise ValueError
        if not isinstance(info["features"], dict) or not 1 <= fps <= 1000:
            raise ValueError
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise EpisodeError("meta/info.json is missing or unreadable.") from exc
    if not version.startswith("v3."):
        raise EpisodeError(f"Dataset format {version} is not supported (only v3.0).")
    return info


def _cameras(info: dict[str, Any]) -> list[str]:
    return [
        key.removeprefix(VIDEO_PREFIX)
        for key, value in info["features"].items()
        if key.startswith(VIDEO_PREFIX)
        and isinstance(value, dict)
        and value.get("dtype") == "video"
    ]


def _joints(info: dict[str, Any]) -> list[str]:
    names = _dict(info["features"].get("action")).get("names")
    return [str(name) for name in names] if isinstance(names, list) else []


def _dict(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _bytes(about, names: list[str]) -> int:
    """What these columns of a parquet file take when they are read, as the file itself says."""
    wanted = tuple(name + "." for name in names)  # a list is "tasks.list.element" there
    groups = [about.row_group(i) for i in range(about.num_row_groups)]
    return sum(
        column.total_uncompressed_size
        for group in groups
        for column in map(group.column, range(group.num_columns))
        if (column.path_in_schema + ".").startswith(wanted)
    )


def _rows(root: Path) -> list[dict[str, Any]]:
    """The episode table, only the columns that are used here."""
    pq = _parquet()
    rows: list[dict] = []
    left = MAX_TABLE_BYTES
    files = sorted(root.glob("meta/episodes/chunk-*/file-*.parquet"))
    for file in files:
        try:
            file = _inside(root, file)
            about = pq.read_metadata(file)
            if len(rows) + about.num_rows > MAX_EPISODES:
                raise ValueError
            names = [n for n in about.schema.to_arrow_schema().names if COLUMN.fullmatch(n)]
            if _bytes(about, names) > left:
                raise ValueError
            # A word that every row repeats is stored once: only what was read tells its size.
            with pq.ParquetFile(file) as table:
                for batch in table.iter_batches(BATCH, columns=names):
                    left -= batch.nbytes
                    if left < 0:
                        raise ValueError
                    rows += batch.to_pylist()
        except EpisodeError:
            raise
        except Exception as exc:  # pyarrow raises its own types for a damaged file
            raise EpisodeError(DAMAGED_TABLE) from exc
    if not files:
        raise EpisodeError("No episode has been saved yet.")
    for row in rows:
        if type(row.get("episode_index")) is not int or type(row.get("length")) is not int:
            raise EpisodeError(DAMAGED_TABLE)
        if row["episode_index"] < 0 or row["length"] < 1:
            raise EpisodeError(DAMAGED_TABLE)
    return sorted(rows, key=lambda r: r["episode_index"])


def _row(root: Path, index: int) -> dict[str, Any]:
    for row in _rows(root):
        if row["episode_index"] == index:
            return row
    raise EpisodeError(f"There is no episode {index}.")


def _file(root: Path, info: dict, template_key: str, row: dict, prefix: str, **extra) -> Path:
    """A data or video file named by the dataset's own template, inside the dataset only."""
    try:
        template = str(info[template_key])
        if re.search(r"[{}]", FIELD.sub("", template)):
            raise ValueError
        name = template.format(
            chunk_index=row[f"{prefix}chunk_index"],
            file_index=row[f"{prefix}file_index"],
            **extra,
        )
    except (KeyError, ValueError, TypeError, AttributeError, IndexError) as exc:
        raise EpisodeError(OUTSIDE) from exc
    return _inside(root, name)


def _data_file(root: Path, info: dict, row: dict) -> Path:
    return _file(root, info, "data_path", row, "data/")


def _video_file(root: Path, info: dict, row: dict, camera: str) -> Path:
    key = VIDEO_PREFIX + camera
    return _file(root, info, "video_path", row, f"videos/{key}/", video_key=key)


def _sidecar(root: Path) -> dict:
    for name in (SIDECAR, *OLD_SIDECARS):
        _inside(root, Path("meta") / name)
    return read_sidecar(root)


def _notes(root: Path) -> dict[int, dict]:
    """What was noted about each episode while it was recorded."""
    entries = _sidecar(root).get("episodes")
    return {
        e["index"]: e
        for e in (entries if isinstance(entries, list) else [])
        if isinstance(e, dict) and type(e.get("index")) is int
    }


def _summary(root: Path, info: dict, row: dict, note: dict) -> dict[str, Any]:
    index, length = row["episode_index"], row["length"]
    problems = ["timing"] if note.get("timing_ok") is False else []
    still, joints = note.get("still_joints"), _joints(info)
    if isinstance(still, list):
        body = [name for name in joints if name != GRIPPER]
        if body and all(name in still for name in body):
            problems.append("arm_still")
        if GRIPPER in still:
            problems.append("gripper_still")
    try:
        files = [_data_file(root, info, row)]
        files += [_video_file(root, info, row, c) for c in _cameras(info)]
        if not all(f.is_file() for f in files):
            problems.append("missing_file")
    except EpisodeError:
        problems.append("missing_file")
    tasks, success = row.get("tasks"), _dict(note.get("sim")).get("success")
    return {
        "index": index,
        "length": length,
        "duration_s": round(length / float(info["fps"]), 2),
        "task": str(tasks[0]) if isinstance(tasks, list) and tasks else "",
        "problems": problems,
        "success": success if isinstance(success, bool) else None,
    }


def list_episodes(
    root: str | Path, offset: int = 0, limit: int = PAGE, around: int | None = None
) -> dict[str, Any]:
    """One page: from ``offset``, or the one with the episode ``around`` (the first without it)."""
    root = Path(root)
    info = _info(root)
    rows = _rows(root)
    if around is not None:
        at = next((i for i, row in enumerate(rows) if row["episode_index"] == around), 0)
        offset = at // limit * limit
    notes = _notes(root)
    return {
        "total": len(rows),
        "offset": offset,
        "fps": float(info["fps"]),
        "cameras": _cameras(info),
        "quality_known": bool(notes),
        "episodes": [
            _summary(root, info, row, notes.get(row["episode_index"], {}))
            for row in rows[offset : offset + limit]
        ],
    }


def _thin(count: int) -> list[int]:
    if count <= MAX_POINTS:
        return list(range(count))
    return [round(i * (count - 1) / (MAX_POINTS - 1)) for i in range(MAX_POINTS)]


def _numbers(vector) -> list[float | None]:
    return [round(float(v), 3) if math.isfinite(v) else None for v in vector]


def _frames(root: Path, info: dict, row: dict) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Every frame of an episode: its times, and a row of joint values for each."""
    pq, length = _parquet(), row["length"]
    if length > MAX_FRAMES:
        raise EpisodeError("This episode is too long to be shown.")
    try:
        file, names = _data_file(root, info, row), ["timestamp", "action", "observation.state"]
        if _bytes(pq.read_metadata(file), names) > MAX_DATA_BYTES:
            raise ValueError
        table = pq.read_table(
            file,
            columns=names,
            filters=[("episode_index", "=", row["episode_index"])],
        )
        if not table.num_rows:
            raise EpisodeError("The joint data file has no frames for this episode.")
        if table.num_rows != length:
            raise EpisodeError(
                f"The joint data file has {table.num_rows} frames instead of {length}."
            )
        if table.nbytes > MAX_TABLE_BYTES:
            raise ValueError
        columns = [table.column(name).to_pylist() for name in table.column_names]
        times = np.array(columns[0], dtype=float)
        if times.ndim != 1 or not np.isfinite(times).all() or (np.diff(times) < 0).any():
            raise ValueError
    except EpisodeError:
        raise
    except Exception as exc:
        raise EpisodeError("The joint data file is missing or damaged.") from exc
    try:
        action, state = (np.array(values, dtype=float) for values in columns[1:])
        if action.ndim != 2 or action.shape != state.shape:
            raise ValueError
    except (TypeError, ValueError, OverflowError) as exc:
        raise EpisodeError("Commands and measured positions are not of the same joints.") from exc
    return times, action, state


def episode_detail(root: str | Path, index: int) -> dict[str, Any]:
    root = Path(root)
    info = _info(root)
    row = _row(root, index)
    times, action, state = _frames(root, info, row)
    picked = _thin(len(times))
    names = _joints(info)
    if len(names) != action.shape[1]:
        names = [f"joint {i + 1}" for i in range(action.shape[1])]
    note = _notes(root).get(index, {})
    source, scene = origin(_sidecar(root), note)
    turn = scene.get("gripper_turn")
    return {
        **_summary(root, info, row, note),
        "fps": float(info["fps"]),
        "cameras": _cameras(info),
        "joints": names,
        "source": source,
        "gripper_turn": turn if source == "sim" and type(turn) is int else 0,
        "t": [round(float(t), 4) for t in times[picked]],
        "action": [_numbers(row) for row in action[picked]],
        "state": [_numbers(row) for row in state[picked]],
    }


def episode_frames(root: str | Path, index: int) -> bytes:
    """Every frame as little-endian float32: the time, each joint's command, each joint's
    measured position. A value that is missing is NaN."""
    root = Path(root)
    times, action, state = _frames(root, _info(root), _row(root, index))
    with np.errstate(over="ignore"):
        values = np.column_stack([times, action, state]).astype("<f4")
    values[~np.isfinite(values)] = np.nan
    return values.tobytes()


def video_segment(root: str | Path, index: int, camera: str) -> Segment:
    root = Path(root)
    info = _info(root)
    if camera not in _cameras(info):
        raise EpisodeError("This dataset has no video for that camera.")
    row = _row(root, index)
    file = _video_file(root, info, row, camera)
    if not file.is_file():
        raise EpisodeError("The video file is missing.")
    prefix = f"videos/{VIDEO_PREFIX}{camera}/"
    try:
        start = float(row[prefix + "from_timestamp"])
        end = float(row[prefix + "to_timestamp"])
        frames = int(row["length"])
        if not (0 <= start < end < float("inf")) or frames < 1:
            raise ValueError
    except (KeyError, ValueError, TypeError, OverflowError) as exc:
        raise EpisodeError("The episode table has no usable video range.") from exc
    return Segment(file, start, end, frames, float(info["fps"]), index)
