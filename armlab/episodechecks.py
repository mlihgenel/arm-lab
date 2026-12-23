"""Advisory motion checks for LeRobot episodes.

Adapted from hashtag-robotics-app (fcb8e7c), with permission of its author.
"""

from __future__ import annotations

import hashlib
import json
import logging
import struct
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

log = logging.getLogger(__name__)
STILL = 1.0
GRIPPER = "gripper.pos"
ACTION = "action"
STATE = "observation.state"


@dataclass
class EpisodeMotion:
    index: int
    still_joints: list[str] = field(default_factory=list)
    arm_still: bool = False
    gripper_still: bool | None = None
    arm_did_not_follow: bool = False
    duplicate_of: int | None = None


def fingerprint(action, state) -> str:
    """Hash both frame arrays with a fixed byte order, dtype and shape encoding."""
    digest = hashlib.sha256()
    for values in (action, state):
        array = np.asarray(values, dtype="<f8", order="C")
        digest.update(struct.pack("<Q", array.ndim))
        for size in array.shape:
            digest.update(struct.pack("<Q", size))
        digest.update(array.tobytes())
    return digest.hexdigest()


def _motion(index: int, names: list[str], action, state) -> EpisodeMotion:
    still = [name for name, span in zip(names, action, strict=True) if span <= STILL]
    body = [i for i, name in enumerate(names) if name != GRIPPER]
    arm_still = bool(body) and all(action[i] <= STILL for i in body)
    return EpisodeMotion(
        index=index,
        still_joints=still,
        arm_still=arm_still,
        gripper_still=GRIPPER in still if GRIPPER in names else None,
        arm_did_not_follow=bool(body) and not arm_still and all(state[i] <= STILL for i in body),
    )


def warnings(found: list[EpisodeMotion]) -> list[str]:
    result = []
    all_grippers_still = bool(found) and all(e.gripper_still is True for e in found)
    for episode in found:
        label = f"Episode {episode.index + 1}"
        if episode.arm_still:
            result.append(f"{label}: the arm never moved")
        if episode.gripper_still and not all_grippers_still:
            result.append(f"{label}: the gripper never moved")
        if episode.arm_did_not_follow:
            result.append(f"{label}: the arm did not follow")
        if episode.duplicate_of is not None:
            result.append(f"{label} is a copy of episode {episode.duplicate_of + 1}")
    if all_grippers_still:
        result.append("The gripper never moved in any episode")
    return result


def _bounds(row: dict, key: str, width: int) -> tuple[np.ndarray, np.ndarray] | None:
    low = row.get(f"stats/{key}/min")
    high = row.get(f"stats/{key}/max")
    if low is None or high is None:
        return None
    low, high = np.asarray(low, dtype=float), np.asarray(high, dtype=float)
    if (
        low.shape != (width,)
        or high.shape != (width,)
        or not np.isfinite(low).all()
        or not np.isfinite(high).all()
        or (low > high).any()
    ):
        raise ValueError("invalid motion statistics")
    return low, high


def _frames(path: Path, wanted: set[int] | None, width: int) -> dict:
    """Read just the joint columns, grouping shared parquet files by episode."""
    import pyarrow.parquet as pq

    grouped = defaultdict(list)
    columns = ["episode_index", "frame_index", ACTION, STATE]
    for file in sorted(path.glob("data/**/*.parquet")):
        if wanted is not None:
            # Parquet filters avoid loading frames of unrelated episodes.
            rows = pq.read_table(
                file, columns=columns, filters=[("episode_index", "in", sorted(wanted))]
            )
        else:
            rows = pq.ParquetFile(file).read(columns=columns)
        for row in rows.to_pylist():
            grouped[row["episode_index"]].append(row)
    result = {}
    for index, rows in grouped.items():
        rows.sort(key=lambda r: r["frame_index"])
        if [r["frame_index"] for r in rows] != list(range(len(rows))):
            raise ValueError("invalid frame indices")
        arrays = tuple(np.asarray([r[key] for r in rows], dtype=float) for key in (ACTION, STATE))
        if any(a.shape != (len(rows), width) or not np.isfinite(a).all() for a in arrays):
            raise ValueError("invalid frame data")
        result[index] = arrays
    return result


def _read(path: Path) -> list[EpisodeMotion]:
    import pyarrow.parquet as pq

    info = json.loads((path / "meta/info.json").read_text(encoding="utf-8"))
    names = info["features"][ACTION]["names"]
    state_names = info["features"][STATE]["names"]
    if (
        not isinstance(names, list)
        or not names
        or not all(isinstance(name, str) for name in names)
        or len(set(names)) != len(names)
        or state_names != names
    ):
        raise ValueError("unsupported joint schema")
    width = len(names)
    rows = []
    for file in sorted(path.glob("meta/episodes/**/*.parquet")):
        rows.extend(pq.ParquetFile(file).read().to_pylist())
    rows.sort(key=lambda row: row["episode_index"])
    arrays = {}
    if not rows:
        arrays = _frames(path, None, width)
        rows = [
            {"episode_index": index, "length": len(pair[0])}
            for index, pair in sorted(arrays.items())
        ]
    if not rows:
        raise ValueError("no episodes")
    if [r["episode_index"] for r in rows] != list(range(len(rows))):
        raise ValueError("invalid episode indices")
    missing = {
        r["episode_index"]
        for r in rows
        if any(_bounds(r, key, width) is None for key in (ACTION, STATE))
    }
    if missing - arrays.keys():
        arrays.update(_frames(path, missing - arrays.keys(), width))

    found = []
    signatures = defaultdict(list)
    for row in rows:
        index, length = row["episode_index"], row["length"]
        if length <= 0:
            raise ValueError("empty episode")
        if index in missing:
            pair = arrays[index]
            if len(pair[0]) != length:
                raise ValueError("wrong episode length")
            bounds = [(a.min(axis=0), a.max(axis=0)) for a in pair]
        else:
            bounds = [_bounds(row, key, width) for key in (ACTION, STATE)]
        spans = [high - low for low, high in bounds]
        found.append(_motion(index, names, *spans))
        # Bounds cheaply narrow the candidates. Frame order and both arrays
        # must still agree before we identify a copy.
        signature = (length, *(tuple(v) for pair in bounds for v in pair))
        signatures[signature].append(index)

    candidates = {i for indices in signatures.values() if len(indices) > 1 for i in indices}
    if candidates - arrays.keys():
        arrays.update(_frames(path, candidates - arrays.keys(), width))
    for indices in signatures.values():
        if len(indices) < 2:
            continue
        seen = defaultdict(list)
        for index in indices:
            pair = arrays[index]
            if len(pair[0]) != rows[index]["length"]:
                raise ValueError("wrong episode length")
            digest = fingerprint(*pair)
            for first in seen[digest]:
                if all(np.array_equal(a, b) for a, b in zip(pair, arrays[first], strict=True)):
                    found[index].duplicate_of = first
                    break
            else:
                seen[digest].append(index)
    return found


def read(path: Path) -> list[EpisodeMotion]:
    """Read episode motion without decoding video. Unsupported data is advisory."""
    try:
        return _read(Path(path))
    except Exception as exc:  # noqa: BLE001 - optional check across imported datasets
        log.warning("episode motion check unavailable: %s", type(exc).__name__)
        return []
