"""Build the same restricted dataset payload for SSH and Hub transfers."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

METADATA = {
    "meta/info.json",
    "meta/stats.json",
    "meta/tasks.parquet",
    "meta/subtasks.parquet",
    "meta/tasks.jsonl",
    "meta/episodes.jsonl",
    "meta/episodes_stats.jsonl",
}
SIDECARS = {"meta/armlab.json", "meta/robotlab.json"}
PAYLOAD = re.compile(
    r"(?:data|meta/episodes)/chunk-[0-9]+/(?:file|episode)-[0-9]+\.parquet"
    r"|videos/(?:[A-Za-z0-9_][A-Za-z0-9_.-]*/chunk-[0-9]+"
    r"|chunk-[0-9]+/[A-Za-z0-9_][A-Za-z0-9_.-]*)/(?:file|episode)-[0-9]+\.mp4"
)
SOURCES = ("real", "sim", "mock")  # which arm an episode was recorded with
MIXED = "mixed"  # a merged dataset of several sources: every episode has its own
SAFE_REMOTE_NAME = re.compile(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*")


def transfer_plan(
    destination: str,
    files: dict[str, int],
    existing: dict[str, int | None],
    *,
    revision: str | None = None,
    fingerprints: dict[str, str] | None = None,
) -> dict:
    remove = sorted(existing.keys() - files.keys())
    if any(
        not SAFE_REMOTE_NAME.fullmatch(name) or any(part in (".", "..") for part in name.split("/"))
        for name in remove
    ):
        raise ValueError("destination contains a file name that cannot be safely replaced")
    payload = json.dumps(
        [destination, files, existing, revision, fingerprints or {}], sort_keys=True
    ).encode()
    return {
        "destination": destination,
        "files": sorted(files),
        "bytes": sum(files.values()),
        "replace": sorted(files.keys() & existing.keys()),
        "remove": remove,
        "approval": hashlib.sha256(payload).hexdigest(),
    }


def require_approval(plan: dict, approval: str | None) -> None:
    if approval is not None and approval != plan["approval"]:
        raise RuntimeError("the transfer changed; review the destination again")
    if plan["remove"] and approval is None:
        raise RuntimeError(
            f"destination has files that would be removed, e.g. {plan['remove'][0]!r}; "
            "review and approve the transfer in the panel"
        )


def _sources(root: Path) -> Iterator[tuple[Path, str]]:
    for top in ("meta", "data", "videos"):
        base = root / top
        if base.resolve() != base:
            continue
        for folder, dirs, names in os.walk(base):
            parent = Path(folder)
            dirs[:] = sorted(name for name in dirs if (parent / name).resolve() == parent / name)
            for name in sorted(names):
                source = parent / name
                relative = source.relative_to(root).as_posix()
                if relative not in METADATA | SIDECARS and not PAYLOAD.fullmatch(relative):
                    continue
                if stat.S_ISREG(source.lstat().st_mode):
                    yield source, relative
                elif relative in SIDECARS:
                    # Staging would leave it out silently while a read of the original follows
                    # it: refuse, so the preview, the validation and the transfer agree.
                    raise ValueError(f"{relative} is a link, not a file; replace it with the file")


def _sidecar_bytes(source: Path) -> bytes:
    raw = json.loads(source.read_text(encoding="utf-8"))
    return sidecar_payload(raw)


def sidecar_payload(raw: dict) -> bytes:
    if not isinstance(raw, dict):
        raise ValueError("dataset sidecar must be a JSON object")
    # Keep what a receiving arm-lab needs to interpret the recording. Local
    # validation, repair and transfer history can contain machine paths.
    fields = (
        "task",
        "source",
        "sim",
        "created_at",
        "calibration",
        "versions",
        "episodes_saved",
        "recording_status",
    )
    payload = {key: raw[key] for key in fields if key in raw}
    payload.update(merged_record(raw))
    return json.dumps(payload).encode("utf-8")


def merged_record(raw: dict) -> dict:
    """What anybody who receives a merged dataset must know: that it is one, and which arm every
    episode is from. No names, folders or uploads of the originals. ``raw`` may come from anywhere:
    only values of the expected kind are kept. Empty for a dataset that was not merged."""
    if "merged" not in raw:
        return {}

    def items(value) -> list[dict]:
        return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []

    def count(value) -> bool:
        return type(value) is int and value >= 0

    def digest(value) -> bool:
        return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value) is not None

    def source(value, *more) -> dict:
        known = isinstance(value, str) and value in (*SOURCES, *more)
        return {"source": value} if known else {}

    merged = raw["merged"] if isinstance(raw["merged"], dict) else {}
    origins = [
        {"digest": s["digest"], "episodes": s["episodes"], **source(s.get("source"), MIXED)}
        for s in items(merged.get("sources"))
        if digest(s.get("digest")) and count(s.get("episodes"))
    ]
    rows = []
    for row in items(raw.get("episodes")):
        if not count(row.get("index")):
            continue
        kept = {"index": row["index"], **source(row.get("source"))}
        first = row.get("from")
        if isinstance(first, dict) and digest(first.get("digest")) and count(first.get("episode")):
            kept["from"] = {"digest": first["digest"], "episode": first["episode"]}
        rows.append(kept)
    return {**source(raw.get("source"), MIXED), "merged": {"sources": origins}, "episodes": rows}


def dataset_files(path: Path) -> dict[str, int]:
    """The payload ``stage_dataset`` would build (relative name -> size), without copying.

    A preview needs only names and sizes; staging a large dataset on another volume would
    copy every video for one click."""
    files = {}
    for source, name in _sources(path.resolve()):
        files[name] = len(_sidecar_bytes(source)) if name in SIDECARS else source.stat().st_size
    if "meta/info.json" not in files:
        raise ValueError("dataset has no regular meta/info.json file")
    return files


@contextmanager
def _transfer_directory(job_path: Path | None) -> Iterator[Path]:
    if job_path is None:
        with TemporaryDirectory(prefix="armlab-transfer-") as directory:
            yield Path(directory)
        return
    job_path.mkdir(mode=0o700)
    try:
        yield job_path
    finally:
        shutil.rmtree(job_path)


@contextmanager
def stage_dataset(
    path: Path, job_path: Path | None = None
) -> Iterator[tuple[Path, dict[str, int]]]:
    """Expose only approved files to transfer tools that walk an entire directory."""
    with _transfer_directory(job_path) as root:
        files = {}
        for source, name in _sources(path.resolve()):
            dest = root / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            if name in SIDECARS:
                dest.write_bytes(_sidecar_bytes(source))
            elif name.startswith("meta/"):
                shutil.copyfile(source, dest)
            else:
                # Data/video shards are immutable during an arm-lab transfer.
                # Use a regular copy when the temporary folder is on another volume.
                try:
                    os.link(source, dest, follow_symlinks=False)
                except OSError:
                    shutil.copyfile(source, dest, follow_symlinks=False)
                if not stat.S_ISREG(dest.lstat().st_mode):
                    raise ValueError("dataset changed while preparing the transfer")
            files[name] = dest.stat().st_size
        if "meta/info.json" not in files:
            raise ValueError("dataset has no regular meta/info.json file")
        yield root, files
