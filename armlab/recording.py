"""Dataset recording backends and dataset listing (docs/architecture.md, Recording).

The worker owns the recording state machine; this module only knows how to write frames.
Threading contract: ``add_frame`` / ``discard_episode`` run on the worker thread, ``save_episode``
and ``close`` run on a background thread while the worker keeps tele-operating, and the worker
never calls ``add_frame`` while a save is in progress, so the dataset is never used concurrently.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import math
import os
import re
import shutil
import sys
import threading
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

from armlab import datasets_tools, oscompat
from armlab.gcutil import freeze_startup_objects
from armlab.hw import lerobot_compat
from armlab.hw.base import Positions
from armlab.sim.scene import DEFAULT_SCENE
from armlab.transfer_files import MIXED, SOURCES

log = logging.getLogger(__name__)

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
SIDECAR = "armlab.json"  # our own metadata next to LeRobot's meta/info.json
OLD_SIDECARS = ("robotlab.json",)  # datasets recorded before the project was renamed
MIN_EPISODE_S = 1.0  # the panel uses the same bounds
DEFAULT_COUNTDOWN_S = 3.0
DISK_MARGIN_BYTES = 1 << 30  # free space kept beyond two episodes' worth of frames


class DatasetBackend(Protocol):
    path: Path

    def add_frame(self, observation: dict[str, Any], action: Positions) -> None: ...

    def frames_in_buffer(self) -> int: ...

    def discard_episode(self) -> None: ...

    def save_episode(self) -> None:
        """Write the buffered episode (may take seconds: video encoding). Once it returns, the
        episode survives a crash or a power cut."""

    def close(self) -> None:
        """Encode anything batched and finalize; the dataset is complete afterwards."""

    def recover(self) -> int | None:
        """After a failed save and ``close``: remove what the failed episode left behind.
        Returns the number of episodes kept, or None if the dataset could not be repaired."""

    def validate(self) -> list[str]:
        """Check the closed dataset; returns what is wrong with it."""


class DatasetFactory(Protocol):
    def __call__(
        self, path: Path, repo_id: str, task: str, fps: int, *, append: bool = False
    ) -> DatasetBackend:
        """A new dataset at ``path``, or with ``append`` the existing one, ready for more
        episodes. Raises ValueError when the existing dataset does not fit this setup."""


# ---------------------------------------------------------------- validation / sidecar


def validate_request(args: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    """Check record_start args. Returns (clean args, None) or (None, error message)."""
    name = str(args.get("dataset", "")).strip()
    task = str(args.get("task", "")).strip()
    if not NAME_RE.fullmatch(name):
        return None, "dataset name: lowercase letters, digits, _ and - only (max 64 characters)"
    if not 1 <= len(task) <= 200:
        return None, "task description must be 1-200 characters"
    try:
        episodes = int(args.get("episodes", 0))
        episode_s = float(args.get("episode_s", 0))
        countdown_s = float(args.get("countdown_s", DEFAULT_COUNTDOWN_S))
    except (TypeError, ValueError):
        return None, "episode count and durations must be numbers"
    if not 1 <= episodes <= 500:
        return None, "episode count must be 1-500"
    if not MIN_EPISODE_S <= episode_s <= 600:
        return None, "episode duration must be 1-600 s"
    if not 0 <= countdown_s <= 10:
        return None, "countdown must be 0-10 s"
    append = args.get("append", False)
    if not isinstance(append, bool):
        return None, "append must be true or false"
    only_successes = args.get("only_successes", False)
    if not isinstance(only_successes, bool):
        return None, "only_successes must be true or false"
    review = args.get("review", False)
    if not isinstance(review, bool):
        return None, "review must be true or false"
    # `reset_s` (old fixed pause between episodes) is ignored: the user starts each episode.
    return {
        "dataset": name,
        "task": task,
        "episodes": episodes,
        "episode_s": episode_s,
        "countdown_s": countdown_s,
        "append": append,
        "only_successes": only_successes,
        "review": review,
    }, None


def write_sidecar(path: Path, data: dict[str, Any]) -> None:
    oscompat.atomic_write_text(
        path / "meta" / SIDECAR, json.dumps(data, indent=2, ensure_ascii=False)
    )


def _dict(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _number(value: Any, *, count: bool = False) -> int | float | None:
    """A finite number from a file of unknown origin (a count: a whole number, not negative)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    if count:
        return int(value) if value >= 0 and value == int(value) else None
    return value if value > 0 else None


def _list(value: Any) -> list:
    return value if isinstance(value, list) else []


def _timing_episodes(episodes: list[Any], total: int | None, fps: float | None) -> list[dict]:
    """The marked episodes with what was measured, by index. One without a usable index, from a
    damaged file, cannot be named."""
    found = {}
    for e in episodes:
        index = _number(e.get("index"), count=True)
        if index is None or (total is not None and index >= total):
            continue
        frames, wall_s = _number(e.get("frames"), count=True), _number(e.get("wall_s"))
        missing = None
        if frames is not None and wall_s and fps:
            missing = max(0, round(wall_s * fps) - frames)
        reused = _number(e.get("dup_frames"), count=True)
        found[index] = {
            "index": index,
            "frames": frames,
            "dup_frames": reused,
            "missing": missing,
        }
        if (speed := _number(e.get("realtime_factor"))) is not None:
            found[index]["realtime_factor"] = speed
    return [found[index] for index in sorted(found)]


def _successes(episodes: list[Any], total: int | None) -> dict[str, int] | None:
    """In how many of the simulated episodes with a known result the cube ended in the bin."""
    results = {}
    for e in episodes:
        index = _number(_dict(e).get("index"), count=True)
        success = _dict(_dict(e).get("sim")).get("success")
        if index is not None and (total is None or index < total) and isinstance(success, bool):
            results[index] = success
    return {"known": len(results), "in_bin": sum(results.values())} if results else None


NEW_META = ("info.json", "stats.json", SIDECAR, "tasks.parquet", "tasks.jsonl")


def remove_new_dataset(path: Path) -> bool:
    """Delete the folder a failed start made, if it can only be that: nothing but the metadata a
    new dataset starts with, and no episode. Anything else (a restored or copied dataset, an
    older sidecar, an unknown file) may be somebody else's, and is left alone."""
    try:
        for file in path.rglob("*"):
            if not file.is_file() and not file.is_symlink():
                continue
            parts = file.relative_to(path).parts
            if len(parts) != 2 or parts[0] != "meta" or parts[1] not in NEW_META:
                log.warning("%s holds %s; not removing the folder", path, "/".join(parts))
                return False
        for name, key in (("info.json", "total_episodes"), (SIDECAR, "episodes_saved")):
            try:
                data = json.loads((path / "meta" / name).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(data, dict) and data.get(key):
                log.warning("%s already holds episodes; not removing the folder", path)
                return False
    except OSError:
        return False
    shutil.rmtree(path, ignore_errors=True)
    if path.exists():
        log.warning("could not remove %s", path)
        return False
    return True


def read_sidecar(path: Path) -> dict[str, Any]:
    for name in (SIDECAR, *OLD_SIDECARS):
        try:
            data = json.loads((path / "meta" / name).read_text(encoding="utf-8"))
        except FileNotFoundError:
            continue
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}
    return {}


def episode_bytes(cameras: list[tuple[int, int]], fps: float, episode_s: float) -> int:
    """Disk space one episode needs while it is recorded: uncompressed frames (deleted after
    encoding) plus about 5% for the video and the joint data."""
    return int(sum(w * h * 3 for w, h in cameras) * fps * episode_s * 1.05)


def free_bytes(folder: Path) -> int | None:
    """Free space where ``folder`` is (or will be) created; None if it cannot be asked."""
    for candidate in (folder, *folder.parents):
        if candidate.exists():
            try:
                return shutil.disk_usage(candidate).free
            except OSError:
                return None
    return None


def disk_shortfall(folder: Path, need: int) -> str | None:
    """Why an episode of ``need`` bytes should not be started, or None."""
    free = free_bytes(folder)
    if free is None or free >= 2 * need + DISK_MARGIN_BYTES:
        return None
    return (
        f"not enough disk space: {free / 1e9:.1f} GB free, "
        f"about {(2 * need + DISK_MARGIN_BYTES) / 1e9:.1f} GB wanted for episodes this long"
    )


def episodes_in(path: Path) -> int | None:
    """Episodes ``meta/info.json`` counts (what LeRobot continues from), None if unreadable."""
    try:
        info = json.loads((path / "meta" / "info.json").read_text(encoding="utf-8"))
        return int(info["total_episodes"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


UNREADABLE_CAMERAS = "the dataset's camera information cannot be read: it is not a LeRobot dataset"


def camera_schema_problem(info: object, cameras: dict[str, tuple[int, int]]) -> str | None:
    """Why the cameras of ``info.json`` and the device's ``cameras`` (name -> (height, width))
    cannot share one dataset, or None. Never raises: whatever ``info`` holds is checked.

    This is an early filter for the clear cases (a camera more or less, another size, a
    different shape or type). LeRobot's own comparison, with the axis names, still runs when the
    dataset is opened."""
    features = info.get("features") if isinstance(info, dict) else None
    if not isinstance(features, dict) or not features:
        return UNREADABLE_CAMERAS
    prefix = "observation.images."
    recorded: dict[str, dict] = {}
    for key, feature in features.items():
        if isinstance(key, str) and key.startswith(prefix):
            if not isinstance(feature, dict):
                return UNREADABLE_CAMERAS
            recorded[key.removeprefix(prefix)] = feature
    missing = sorted(set(recorded) - set(cameras))
    if missing:
        return f"the dataset has cameras this device does not: {', '.join(missing)}"
    extra = sorted(set(cameras) - set(recorded))
    if extra:
        return f"this device has cameras the dataset does not: {', '.join(extra)}"
    for name, feature in recorded.items():
        dtype = feature.get("dtype")
        if dtype is not None and dtype not in ("video", "image"):
            return f"camera {name} is stored as {dtype}, not as video or images"
        shape = feature.get("shape")
        height, width = cameras[name]
        if shape is not None and (
            not isinstance(shape, list)
            or len(shape) != 3
            or not all(isinstance(n, int) and not isinstance(n, bool) for n in shape)
        ):
            return f"camera {name} has an unreadable shape in the dataset: {shape}"
        if shape is not None and shape != [height, width, 3]:
            return (
                f"camera {name} was recorded as {shape} (height, width, channels), "
                f"this device records {[height, width, 3]}"
            )
    return None


def _source_problem(side: dict[str, Any], source: str, sim: dict[str, Any]) -> str | None:
    """Simulated and other episodes never share a dataset, nor do two different simulations. A
    dataset without a source (older ones) counts as not simulated."""
    if side.get("source") == MIXED:
        return "the dataset mixes real and simulated episodes; record a new one"
    if source != "sim":
        if side.get("source") == "sim":
            return "the dataset was recorded in simulation; record a new one with this arm"
        return None
    if side.get("source") != "sim":
        return "the dataset was not recorded in simulation; record a new one"
    old = _dict(side.get("sim"))
    if old.get("method") != sim.get("method"):
        return "the episodes of this dataset were generated; record a new one"
    if (name := scene_name(old)) != scene_name(sim):
        return (
            f"the dataset was recorded in the {name} scene, now it is the {scene_name(sim)} "
            f"scene: disconnect and choose {name} on the Operate page"
        )
    if old.get("scene_id") != sim.get("scene_id"):
        return "the simulated scene changed since this dataset was recorded; record a new one"
    if old.get("gripper_turn") != sim.get("gripper_turn"):
        return (
            f"the dataset was recorded with the gripper turned {old.get('gripper_turn')} degrees, "
            f"now it is {sim.get('gripper_turn')}: turn it on the Operate page"
        )
    return None


def append_problem(
    path: Path,
    fps: int,
    calibration: dict[str, str | None],
    cameras: dict[str, tuple[int, int]] | None = None,
    *,
    source: str | None = None,
    sim: dict[str, Any] | None = None,
) -> str | None:
    """Why more episodes must not be added to the dataset at ``path``, or None.

    ``source`` and ``sim`` are what ``new_sidecar`` would write now; without ``source`` they
    are not compared.

    With ``cameras`` (name -> (height, width)) the cameras are compared too, before a session
    opens, instead of at the first frame."""
    try:
        info = json.loads((path / "meta" / "info.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "there is no readable dataset with this name"
    side = read_sidecar(path)
    if "imported" in side:
        return "added datasets cannot be continued"
    if "merged" in side:
        return "merged datasets cannot be continued: record a new one and merge it"
    if not side:
        return "only datasets recorded with arm-lab can be continued"
    status = side.get("recording_status")
    if status not in ("complete", "repaired"):
        return "the dataset was not completed: run `armlab dataset repair` first"
    if (side.get("validation") or {}).get("ok") is False:
        return "the dataset failed its check: see `armlab dataset validate`"
    total = episodes_in(path)
    if not total:
        return "the dataset has no episodes: record it as a new dataset"
    if side.get("episodes_saved") != total:
        return (
            f"the dataset holds {total} episodes but its record says "
            f"{side.get('episodes_saved')}: run `armlab dataset repair` first"
        )
    if info.get("fps") != fps:
        return f"the dataset has {info.get('fps')} fps, this device records {fps}"
    if source is not None and (problem := _source_problem(side, source, sim or {})):
        return problem
    for role, sha in (side.get("calibration") or {}).items():
        if sha and calibration.get(role) and sha != calibration[role]:
            return f"the {role} calibration changed since this dataset was recorded"
    if cameras is not None:
        return camera_schema_problem(info, cameras)
    return None


# ---------------------------------------------------------------- trash

TRASH_DIR = ".trash"  # inside the write root; hidden from the dataset list
# Can a folder be kept open, and deleted from, wherever its path leads meanwhile?
HELD_TRASH = sys.version_info >= (3, 11) and shutil.rmtree.avoids_symlink_attacks


def _trash_folder(root: Path) -> Path:
    """The trash folder, refused if it is a link: emptying it deleted folders outside the root."""
    folder = root / TRASH_DIR
    if folder.is_symlink() or (folder.exists() and not folder.is_dir()):
        raise ValueError(f"{folder} is not a plain folder; move it away first")
    return folder


def trash_dataset(write_root: str | Path, name: str) -> Path:
    """Move a dataset of the write root into its trash folder; nothing is deleted."""
    if not NAME_RE.fullmatch(name):
        raise ValueError("not a dataset name")
    root = Path(write_root).expanduser()
    source = root / name
    if source.is_symlink() or not (source / "meta" / "info.json").is_file():
        raise FileNotFoundError(name)
    target = _trash_folder(root) / f"{name}-{datetime.now():%Y%m%d-%H%M%S}"
    if target.exists():
        target = target.with_name(f"{target.name}-{time.monotonic_ns() % 10000}")
    target.parent.mkdir(exist_ok=True)
    source.rename(target)  # same filesystem: all or nothing
    return target


def trashed(write_root: str | Path) -> list[str]:
    folder = _trash_folder(Path(write_root).expanduser())
    if not folder.is_dir():
        return []
    return sorted(p.name for p in folder.iterdir() if p.is_dir() and not p.is_symlink())


def restore_dataset(write_root: str | Path, entry: str) -> Path:
    """Bring a trashed dataset back under its old name."""
    root = Path(write_root).expanduser()
    if entry not in trashed(root):
        raise FileNotFoundError(entry)
    name = re.sub(r"-\d{8}-\d{6}(-\d+)?$", "", entry)
    if (root / name).exists():
        raise FileExistsError(name)
    (_trash_folder(root) / entry).rename(root / name)
    return root / name


def empty_trash(
    write_root: str | Path,
    entries: list[str] | None = None,
    check: Callable[[int | None], None] | None = None,
) -> int:
    """Delete trashed datasets for good: ``entries`` (the list the user confirmed) or all.

    Entries that arrived after the list was shown are kept. Returns how many were deleted.
    ``check`` raises when this is not the trash that was seen. It is given the opened folder that
    is deleted from, so that nothing can take its place afterwards; without such folders (Windows)
    it is asked before each entry."""
    root = Path(write_root).expanduser()
    present = trashed(root)
    chosen = present if entries is None else [e for e in entries if e in present]
    folder = _trash_folder(root)
    held = os.open(folder, os.O_RDONLY | os.O_NOFOLLOW) if HELD_TRASH and chosen else None
    try:
        if check and held is not None:
            check(held)
        for entry in chosen:
            if held is not None:
                shutil.rmtree(entry, dir_fd=held)
                continue
            if check:
                check(None)
            shutil.rmtree(folder / entry)
    finally:
        if held is not None:
            os.close(held)
    return len(chosen)


def update_sidecar(path: Path, change) -> None:
    """Apply ``change`` to the dataset's own sidecar. Datasets without one are left untouched:
    they were not recorded by arm-lab and may live in a read-only folder."""
    if (path / "meta" / SIDECAR).is_file():
        data = read_sidecar(path)
        change(data)
        write_sidecar(path, data)


# ---------------------------------------------------------------- listing


class DatasetConflict(RuntimeError):
    """The selected folder is ambiguous or no longer matches the catalog."""


def dataset_id(path: Path) -> str:
    """Identify a folder, not its mutable contents or its position in the list."""
    resolved = path.resolve(strict=True)
    return _resolved_id(resolved)


def _resolved_id(resolved: Path) -> str:
    stat = resolved.stat()
    key = os.fsencode(os.path.normcase(resolved)) + f"\0{stat.st_dev}:{stat.st_ino}".encode()
    return hashlib.sha256(key).hexdigest()


def verify_dataset(path: Path, expected: str) -> None:
    try:
        if dataset_id(path) == expected and (path / "meta/info.json").is_file():
            return
    except (OSError, RuntimeError):
        pass
    raise DatasetConflict("dataset changed or disappeared; select it again")


def dataset_source(side: dict[str, Any]) -> str | None:
    """``"sim"``, ``"real"``, ``"mock"`` or, for a merged dataset with more than one of them,
    ``"mixed"``; None where nobody wrote it down (never a guess)."""
    source = side.get("source")
    return source if source in (*SOURCES, MIXED) else None


def scene_name(sim: dict[str, Any]) -> str:
    """The scene by name. Before scenes had names there was only the one with the cube."""
    name = sim.get("scene")
    return name if isinstance(name, str) and name else DEFAULT_SCENE


def _sim_scene(side: dict[str, Any]) -> str | None:
    """The scene of a dataset's simulated episodes; None without any, or in different ones."""
    if "merged" in side:
        parts = [_dict(s) for s in _list(_dict(side.get("merged")).get("sources"))]
        names = {scene_name(_dict(s.get("sim"))) for s in parts if s.get("source") == "sim"}
        return names.pop() if len(names) == 1 else None
    return scene_name(_dict(side.get("sim"))) if side.get("source") == "sim" else None


def _merged(side: dict[str, Any], total: int | None) -> dict[str, Any] | None:
    """What a merged dataset is made of, counted from the episodes it still has; None for others."""
    if "merged" not in side:
        return None
    origins: dict[str, dict[str, Any]] = {}
    for s in _list(_dict(side.get("merged")).get("sources")):
        if isinstance(digest := _dict(s).get("digest"), str):
            name = s.get("name")
            origins[digest] = {
                "name": name if isinstance(name, str) else None,
                "source": dataset_source(s),
                "episodes": 0,
            }
    by_source: dict[str, int] = {}
    seen: set[int] = set()
    for row in map(_dict, _list(side.get("episodes"))):
        index = _number(row.get("index"), count=True)
        if index is None or (total is not None and index >= total) or index in seen:
            continue
        seen.add(index)
        source = dataset_source(row) or "unknown"
        by_source[source] = by_source.get(source, 0) + 1
        digest = _dict(row.get("from")).get("digest")
        if isinstance(digest, str) and digest in origins:
            origins[digest]["episodes"] += 1
    return {"sources": [o for o in origins.values() if o["episodes"]], "by_source": by_source}


def list_datasets(
    write_root: str | Path,
    read_roots: list[str],
    calib_sha: str | None = None,
    *,
    active_path: Path | None = None,
) -> list[dict[str, Any]]:
    """Datasets found under the roots (``<root>/<name>`` or ``<root>/<user>/<name>``)."""
    out: list[dict[str, Any]] = []
    from armlab.dataset_revision import (
        HashCache,
        commit_id,
        last_hub_check,
        quick_status,
        transfer_history,
    )

    cache = HashCache.load()
    roots = [(Path(write_root), "write")] + [(Path(r), "read") for r in read_roots]
    seen: set[Path] = set()
    active_path = None if active_path is None else active_path.resolve()
    for root, kind in roots:
        if not root.is_dir():
            continue
        for info in list(root.glob("*/meta/info.json")) + list(root.glob("*/*/meta/info.json")):
            try:
                parts = info.relative_to(root).parts
                if any(part.startswith(".") for part in parts):
                    continue  # the trash
                name = "/".join(parts[:-2])  # "user/old" on Windows too; symlinks stay unresolved
                source = info.parent.parent
                ds = source.resolve(strict=True)
                linked = ds != root.resolve().joinpath(*parts[:-2])
                identity = _resolved_id(ds)
                if linked:
                    identity = "link-" + hashlib.sha256(os.fsencode(source.absolute())).hexdigest()
                modified = info.stat().st_mtime
            except (OSError, ValueError, RuntimeError) as exc:
                log.warning("skipping dataset %s: %s", info.parent.parent, exc)
                continue
            key = source.absolute() if linked else ds
            if key in seen:
                continue
            seen.add(key)
            try:
                meta = json.loads(info.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(meta, dict):
                continue
            side = read_sidecar(ds)  # edited by hand or by another tool: trust no field's type
            history = _dict(transfer_history(ds, side=side).get("hub"))
            revision_status = (
                "unverified"
                if linked or ds == active_path
                else quick_status(ds, side=side, hub=history, cache=cache)
            )
            cams = [
                k.removeprefix("observation.images.")
                for k, v in _dict(meta.get("features")).items()
                if isinstance(v, dict) and v.get("dtype") in ("video", "image")
            ]
            side_sha = _dict(side.get("calibration")).get("follower")
            marked = [
                e
                for e in _list(side.get("episodes"))
                if isinstance(e, dict) and e.get("timing_ok") is False
            ]
            recording_status = side.get("recording_status")
            if recording_status == "in_progress" and ds != active_path:
                recording_status = "incomplete"
            if recording_status == "complete" and side.get("episodes_saved") != _number(
                meta.get("total_episodes"), count=True
            ):
                recording_status = "incomplete"
            check = _dict(side.get("validation"))
            if recording_status in ("complete", "repaired") and check.get("ok") is False:
                recording_status = "invalid"
            out.append(
                {
                    "name": name,
                    "root_kind": kind,
                    "imported": _dict(side.get("imported")) or None,
                    "source": dataset_source(side),
                    "merged": _merged(side, _number(meta.get("total_episodes"), count=True)),
                    "dataset_id": identity,
                    "linked": linked,
                    "path": str(ds),
                    "episodes": _number(meta.get("total_episodes"), count=True),
                    "frames": _number(meta.get("total_frames"), count=True),
                    "fps": _number(meta.get("fps")),
                    "cameras": cams,
                    "task": side.get("task"),
                    "created_at": side.get("created_at"),
                    "recording_status": recording_status,
                    "problems": (
                        ["Linked folder: select the original in a configured root"]
                        if linked
                        else []
                    )
                    + [p for p in _list(check.get("problems")) if isinstance(p, str)],
                    "warnings": [w for w in _list(check.get("warnings")) if isinstance(w, str)],
                    "timing_problems": len(marked),
                    "timing_episodes": _timing_episodes(
                        marked,
                        _number(meta.get("total_episodes"), count=True),
                        _number(meta.get("fps")),
                    ),
                    "sim_scene": _sim_scene(side),
                    "successes": _successes(
                        _list(side.get("episodes")),
                        _number(meta.get("total_episodes"), count=True),
                    ),
                    "hub": history.get("url"),
                    "hub_revision": commit_id(history.get("revision"))
                    if history.get("verified") is True
                    else None,
                    "revision_status": revision_status,
                    "hub_state": last_hub_check(history),
                    "calibration_ok": None
                    if not side_sha or not calib_sha
                    else side_sha == calib_sha,
                    "_mtime": modified,
                }
            )
    out.sort(key=lambda d: d["_mtime"], reverse=True)
    for d in out:
        del d["_mtime"]
    return out


# ---------------------------------------------------------------- mock backend


class MockDataset:
    """Counts frames and writes a LeRobot-shaped meta/info.json, so listing works on the Mac."""

    save_delay_s = 0.05

    def __init__(
        self,
        path: Path,
        repo_id: str,
        task: str,
        fps: int,
        *,
        slow: bool = False,
        append: bool = False,
        cameras: dict[str, tuple[int, int]] | None = None,
    ):
        if path.exists() and not append:
            raise FileExistsError(path)
        self.cameras = cameras  # name -> (height, width); None: one camera "front", no shape
        self.path = path
        self.repo_id = repo_id
        self.task = task
        self.fps = fps
        self.delay = 1.0 if slow else self.save_delay_s
        self.buffer: list[dict[str, Any]] = []
        self.episode_lengths: list[int] = []
        self.saved_frames: list[dict[str, Any]] = []
        self.closed = False
        self.writer_threads: set[str] = set()
        if append:
            info = json.loads((path / "meta" / "info.json").read_text(encoding="utf-8"))
            count, total = info["total_episodes"], info["total_frames"]
            self.episode_lengths = [total // count] * count if count else []
            if count:
                self.episode_lengths[-1] += total % count
        else:
            path.mkdir(parents=True)
        self._write_info()

    def add_frame(self, observation: dict[str, Any], action: Positions) -> None:
        assert not self.closed
        self.writer_threads.add(threading.current_thread().name)
        self.buffer.append({"obs_keys": sorted(observation), "action": dict(action)})

    def frames_in_buffer(self) -> int:
        return len(self.buffer)

    def discard_episode(self) -> None:
        self.buffer = []

    def save_episode(self) -> None:
        time.sleep(self.delay)
        if not self.buffer:
            raise RuntimeError("no frames to save")
        self.episode_lengths.append(len(self.buffer))
        self.saved_frames += self.buffer
        self.buffer = []
        self._write_info()

    def close(self) -> None:
        self.closed = True
        self._write_info()

    def recover(self) -> int | None:
        self.buffer = []
        return len(self.episode_lengths) or None

    def validate(self) -> list[str]:
        # Mock datasets have no parquet. Their saved frame targets are described
        # by the same per-episode statistics the worker keeps for real recordings.
        from armlab.episodechecks import GRIPPER, EpisodeMotion, warnings
        from armlab.hw.base import JOINTS

        side = read_sidecar(self.path)
        if side:
            body = {f"{j}.pos" for j in JOINTS if j != "gripper"}
            found = []
            by_index = {
                e["index"]: e
                for e in _list(side.get("episodes"))
                if isinstance(e, dict) and isinstance(e.get("index"), int)
            }
            for index in range(len(self.episode_lengths)):
                raw = by_index.get(index, {}).get("still_joints")
                still = (
                    raw if isinstance(raw, list) and all(isinstance(j, str) for j in raw) else None
                )
                found.append(
                    EpisodeMotion(
                        index,
                        still_joints=still or [],
                        arm_still=still is not None and body.issubset(still),
                        gripper_still=None if still is None else GRIPPER in still,
                    )
                )
            side["validation"] = {
                "ok": True,
                "problems": [],
                "warnings": warnings(found),
                "checked_at": datetime.now().isoformat(timespec="seconds"),
            }
            write_sidecar(self.path, side)
        return []

    def _write_info(self) -> None:
        meta = self.path / "meta"
        meta.mkdir(exist_ok=True)
        info = {
            "fps": self.fps,
            "robot_type": "mock",
            "total_episodes": len(self.episode_lengths),
            "total_frames": sum(self.episode_lengths),
            "features": {
                f"observation.images.{name}": (
                    {"dtype": "video"}
                    if size is None
                    else {"dtype": "video", "shape": [size[0], size[1], 3]}
                )
                for name, size in (self.cameras or {"front": None}).items()
            },
        }
        (meta / "info.json").write_text(json.dumps(info), encoding="utf-8")


def mock_dataset_factory(
    slow: bool = False, cameras: dict[str, tuple[int, int]] | None = None
) -> DatasetFactory:
    """Mock datasets. With ``cameras`` (name -> (height, width), from the device file) they
    record the schema of that device, so continuing a mock dataset behaves like a real one."""

    def make(
        path: Path, repo_id: str, task: str, fps: int, *, append: bool = False
    ) -> DatasetBackend:
        return MockDataset(path, repo_id, task, fps, slow=slow, append=append, cameras=cameras)

    return make


# ---------------------------------------------------------------- LeRobot backend


# libx264 settings for episode encoding on a Jetson Orin. LeRobot 0.4's encode_video_frames only
# passes g/crf (preset is libsvtav1-only), so x264 ran its "medium" preset on all 6 cores while
# the arm was being tele-operated. Same output format (h264, yuv420p, g=2, crf=30), cheaper preset.
# LeRobot 0.7 takes these as encoder settings; 0.4 needs the patched encoder below.
X264_OPTIONS = {"preset": "veryfast", "threads": "2"}
PNG_COMPRESS_LEVEL = 0  # temporary frames, deleted after encoding: favour CPU over size


def _encode_video_frames(
    imgs_dir,
    video_path,
    fps,
    vcodec="libsvtav1",
    pix_fmt="yuv420p",
    g=2,
    crf=30,
    fast_decode=0,
    log_level=None,
    overwrite=False,
    preset=None,
    **newer,
):
    """Drop-in for lerobot.datasets.video_utils.encode_video_frames (LeRobot 0.4) that adds
    X264_OPTIONS for h264; every other codec goes to the original function unchanged.

    ``newer`` takes arguments added within the 0.4 line: the 0.4.4 release passes
    ``encoder_threads``, a February 2026 source checkout (on a Jetson Orin) does not. For h264 the
    thread count comes from X264_OPTIONS."""
    import glob

    import av
    from lerobot.datasets import video_utils
    from PIL import Image

    if vcodec != "h264":
        return video_utils.encode_video_frames(
            imgs_dir, video_path, fps, vcodec, pix_fmt, g, crf, fast_decode, log_level, overwrite,
            preset, **newer,
        )  # fmt: skip
    video_path, imgs_dir = Path(video_path), Path(imgs_dir)
    if video_path.exists() and not overwrite:
        log.warning("video already exists, skipping: %s", video_path)
        return None
    video_path.parent.mkdir(parents=True, exist_ok=True)
    frames = sorted(
        glob.glob(str(imgs_dir / ("frame-" + "[0-9]" * 6 + ".png"))),
        key=lambda x: int(x.split("-")[-1].split(".")[0]),
    )
    if not frames:
        raise FileNotFoundError(f"No images found in {imgs_dir}.")
    with Image.open(frames[0]) as first:
        width, height = first.size
    options = dict(X264_OPTIONS)
    if g is not None:
        options["g"] = str(g)
    if crf is not None:
        options["crf"] = str(crf)
    if fast_decode:
        options["tune"] = "fastdecode"
    with av.open(str(video_path), "w") as out:
        stream = out.add_stream(vcodec, fps, options=options)
        stream.pix_fmt, stream.width, stream.height = pix_fmt, width, height
        for path in frames:
            with Image.open(path) as img:
                for packet in stream.encode(av.VideoFrame.from_image(img.convert("RGB"))):
                    out.mux(packet)
        for packet in stream.encode():
            out.mux(packet)
    if not video_path.exists():
        raise OSError(f"Video encoding did not work. File not found: {video_path}.")
    return None


def _configure_lerobot_writer(dataset: Any, patch_encoder: bool) -> None:
    """Keep the LeRobot encoding hooks in one place (lerobot_compat has the line differences)."""
    if patch_encoder:  # 0.4: x264 settings by replacing LeRobot's encoder function
        from lerobot.datasets import lerobot_dataset

        if not getattr(lerobot_dataset, "_armlab_patched", False):
            lerobot_dataset.encode_video_frames = _encode_video_frames
            lerobot_dataset._armlab_patched = True

    writer = lerobot_compat.episode_writer(dataset)
    original_save_image = writer._save_image

    def save_image(image, fpath, compress_level=1):  # LeRobot's signature; its level is ignored
        original_save_image(image, fpath, PNG_COMPRESS_LEVEL)

    writer._save_image = save_image


def _feature_mismatch(robot_type: str, features: dict, meta: Any) -> str | None:
    """Why this robot's frames do not fit the dataset described by ``meta``, or None."""
    if meta.robot_type != robot_type:
        return f"the dataset was recorded with a {meta.robot_type}, this is a {robot_type}"

    def shape(feature: dict) -> tuple:
        return (feature["dtype"], tuple(feature["shape"]), list(feature.get("names") or []))

    for key, feature in features.items():
        if key not in meta.features or shape(meta.features[key]) != shape(feature):
            return f"{key} differs from the dataset (another camera or resolution?)"
    extra = set(meta.camera_keys) - set(features)
    if extra:
        return f"the dataset has cameras this device does not: {', '.join(sorted(extra))}"
    return None


class LeRobotDatasetBackend:
    """Same steps as ``lerobot_record.py`` (feature building, frames, save, finalize)."""

    def __init__(
        self,
        robot: Any,
        path: Path,
        repo_id: str,
        task: str,
        fps: int,
        *,
        vcodec: str,
        batch_encoding_size: int,
        image_writer_threads_per_camera: int,
        append: bool = False,
        streaming_encode: bool = False,
    ) -> None:
        from lerobot.datasets.lerobot_dataset import LeRobotDataset
        from lerobot.datasets.pipeline_features import (
            aggregate_pipeline_dataset_features,
            create_initial_features,
        )
        from lerobot.processor import make_default_processors
        from lerobot.utils.constants import ACTION, OBS_STR

        build_dataset_frame, combine_feature_dicts = lerobot_compat.feature_helpers()

        self._build = build_dataset_frame
        self._ACTION, self._OBS = ACTION, OBS_STR
        self.path = path
        self.task = task
        self._streaming: lerobot_compat.StreamingDatasetWriter | None = None
        teleop_proc, _robot_proc, obs_proc = make_default_processors()
        features = combine_feature_dicts(
            aggregate_pipeline_dataset_features(
                pipeline=teleop_proc,
                initial_features=create_initial_features(action=robot.action_features),
                use_videos=True,
            ),
            aggregate_pipeline_dataset_features(
                pipeline=obs_proc,
                initial_features=create_initial_features(observation=robot.observation_features),
                use_videos=True,
            ),
        )
        n_cams = max(1, len(robot.cameras))
        if batch_encoding_size != 1:
            log.warning(
                "Using per-episode encoding (requested batch size %s): LeRobot batch "
                "encoding requires finalized episode metadata",
                batch_encoding_size,
            )
        video = lerobot_compat.encoder_kwargs(vcodec, X264_OPTIONS)
        video_shapes = {
            key: tuple(feature["shape"])
            for key, feature in features.items()
            if feature["dtype"] == "video"
        }
        use_streaming = (
            streaming_encode
            and vcodec == "h264"
            and bool(video_shapes)
            and all(len(shape) == 3 and shape[-1] == 3 for shape in video_shapes.values())
            and not any(
                feature["dtype"] == "image" or feature.get("is_depth_map")
                for feature in features.values()
            )
        )
        if use_streaming:
            lerobot_compat.StreamingDatasetWriter.ensure_available()
        elif streaming_encode:
            log.info("Streaming encoding requires H.264 RGB video; using the episode encoder")
        threads = 0 if use_streaming else image_writer_threads_per_camera * n_cams
        if append:
            self.ds = lerobot_compat.open_for_append(
                path, repo_id, threads, video, streaming=use_streaming
            )
            mismatch = _feature_mismatch(robot.name, features, self.ds.meta)
            if mismatch:
                self.ds.finalize()
                raise ValueError(mismatch)
        else:
            self.ds = LeRobotDataset.create(
                repo_id,
                fps,
                root=path,
                robot_type=robot.name,
                features=features,
                use_videos=True,
                image_writer_processes=0,
                image_writer_threads=threads,
                batch_encoding_size=1,
                **video,
            )
        try:
            if use_streaming:
                self._streaming = lerobot_compat.StreamingDatasetWriter(
                    self.ds, video_shapes, X264_OPTIONS
                )
            else:
                _configure_lerobot_writer(self.ds, lerobot_compat.needs_encoder_patch(video))
        except BaseException:
            with contextlib.suppress(Exception):
                self.ds.finalize()
            raise
        log.info(
            "LeRobot episode encoding: %s%s%s",
            vcodec,
            f" with {X264_OPTIONS}" if vcodec == "h264" else "",
            " (streaming)" if use_streaming else "",
        )

    def add_frame(self, observation: dict[str, Any], action: Positions) -> None:
        feats = self.ds.features
        obs_frame = self._build(feats, observation, prefix=self._OBS)
        act_frame = self._build(feats, {f"{k}.pos": v for k, v in action.items()}, self._ACTION)
        frame = {**obs_frame, **act_frame, "task": self.task}
        if self._streaming is not None:
            self._streaming.add_frame(frame)
        else:
            self.ds.add_frame(frame)

    def frames_in_buffer(self) -> int:
        writer = lerobot_compat.episode_writer(self.ds)
        buf = writer.episode_buffer if writer is not None else None
        return int(buf.get("size", 0)) if buf else 0

    def discard_episode(self) -> None:
        if self._streaming is not None:
            self._streaming.discard_episode()
        else:
            lerobot_compat.discard_episode_buffer(self.ds)

    def save_episode(self) -> None:
        started = time.time()
        if self._streaming is not None:
            with lerobot_compat.one_file_per_episode(self.ds):
                self._streaming.save_episode()
            lerobot_compat.close_episode_files(self.ds)
            datasets_tools.persist(
                self.path, since=min(started, self._streaming.encoder.started_at)
            )
            return
        missing = lerobot_compat.missing_frames(self.ds)
        if missing:
            raise OSError(f"{missing} camera frame(s) could not be written (disk full?)")
        with lerobot_compat.one_file_per_episode(self.ds):
            lerobot_compat.save_episode(self.ds)
        lerobot_compat.close_episode_files(self.ds)
        datasets_tools.persist(self.path, since=started)

    def close(self) -> None:
        ds = self.ds
        try:
            if self._streaming is not None:
                self._streaming.close()
            elif self.frames_in_buffer():
                self.discard_episode()
        finally:
            ds.finalize()

    def recover(self) -> int | None:
        if self._streaming is not None and not self._streaming.encoder.released:
            log.error("cannot repair dataset while streaming encoder is still closing")
            return None
        report = datasets_tools.repair(self.path)
        return report.kept if report.usable else None

    def validate(self) -> list[str]:
        return datasets_tools.validate(self.path).problems


class _TorchcodecNoise(logging.Filter):
    """LeRobot 0.7 warns with torchcodec's whole traceback each time a dataset is opened on a
    computer whose FFmpeg torchcodec cannot load. Nothing is wrong: say it in one line, once."""

    def __init__(self) -> None:
        super().__init__()
        self._said = False

    def filter(self, record: logging.LogRecord) -> bool:
        if "'torchcodec' is installed but cannot decode" not in record.getMessage():
            return True
        if self._said:
            log.debug("torchcodec cannot load here; using pyav")
            return False
        self._said = True
        record.msg = "torchcodec cannot load here (FFmpeg version); videos are decoded with pyav"
        record.args = ()
        return True


def quiet_torchcodec() -> None:
    logger = logging.getLogger("lerobot.utils.import_utils")
    if not any(isinstance(f, _TorchcodecNoise) for f in logger.filters):
        logger.addFilter(_TorchcodecNoise())


def preload_lerobot() -> None:
    """Import everything that opening a dataset and taking frames import lazily.

    The first import takes seconds (PyTorch, datasets). The agent does it in the background when
    it starts, and Connect waits for it: left to the first recording, it stops the control loop."""
    quiet_torchcodec()
    import av  # noqa: F401
    import torch  # noqa: F401
    from lerobot.datasets import (  # noqa: F401
        compute_stats,
        lerobot_dataset,
        pipeline_features,
        utils,
        video_utils,
    )
    from lerobot.processor import make_default_processors  # noqa: F401
    from lerobot.utils.constants import ACTION  # noqa: F401

    lerobot_compat.feature_helpers()
    lerobot_compat.encoder_kwargs("h264", X264_OPTIONS)
    # Or every later full collection walks PyTorch's objects and pauses all threads.
    freeze_startup_objects()


def lerobot_dataset_factory(robot: Any, cfg: Any) -> DatasetFactory:
    def make(
        path: Path, repo_id: str, task: str, fps: int, *, append: bool = False
    ) -> DatasetBackend:
        return LeRobotDatasetBackend(
            robot,
            path,
            repo_id,
            task,
            fps,
            vcodec=cfg.vcodec,
            batch_encoding_size=cfg.batch_encoding_size,
            image_writer_threads_per_camera=cfg.image_writer_threads_per_camera,
            append=append,
            streaming_encode=getattr(cfg, "streaming_encode", False),
        )

    return make


def new_sidecar(
    task: str,
    device: str,
    calibration: dict[str, str | None],
    versions: dict,
    *,
    source: str | None = None,
    sim: dict[str, Any] | None = None,
) -> dict:
    origin: dict[str, Any] = {} if source is None else {"source": source}
    if sim is not None:
        origin["sim"] = sim
    return {
        "task": task,
        "device": device,
        **origin,
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "calibration": calibration,
        "versions": versions,
        "episodes_saved": 0,
        "recording_status": "in_progress",
    }
