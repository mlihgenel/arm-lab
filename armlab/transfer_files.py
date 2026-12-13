"""Build the same restricted dataset payload for SSH and Hub transfers."""

from __future__ import annotations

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


def _copy_sidecar(source: Path, destination: Path) -> None:
    raw = json.loads(source.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("dataset sidecar must be a JSON object")
    # Keep what a receiving arm-lab needs to interpret the recording. Local
    # validation, repair and transfer history can contain machine paths.
    fields = ("task", "created_at", "calibration", "versions", "episodes_saved", "recording_status")
    payload = {key: raw[key] for key in fields if key in raw}
    destination.write_text(json.dumps(payload), encoding="utf-8")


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
                _copy_sidecar(source, dest)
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
