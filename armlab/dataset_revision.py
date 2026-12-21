"""Content identity of the restricted transfer payload."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import TypedDict

from armlab import oscompat, paths
from armlab.transfer_files import SIDECARS, _sidecar_bytes, _sources


class ManifestEntry(TypedDict):
    path: str
    bytes: int
    sha256: str


def _read_dict(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


class HashCache:
    def __init__(self):
        self.path = paths.state_dir() / "hash-cache.json"
        self.records = {}

    @classmethod
    def load(cls, *, rehash=False):
        cache = cls()
        if not rehash:
            cache.records = _read_dict(cache.path)
        return cache

    def save(self):
        oscompat.atomic_write_text(self.path, json.dumps(self.records), durable=False)

    def lookup(self, path, stat):
        item = self.records.get(str(path))
        if (
            isinstance(item, list)
            and len(item) == 3
            and item[:2] == [stat.st_size, stat.st_mtime_ns]
        ):
            if isinstance(item[2], str) and re.fullmatch("[0-9a-f]{64}", item[2]):
                return item[2]
        return None


def _hash_file(path, advance):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
            advance(len(chunk))
    return digest.hexdigest()


def manifest(path: Path, *, cache: HashCache | None = None, progress=None) -> list[ManifestEntry]:
    sources = []
    total = 0
    for source, name in _sources(path.resolve()):
        stat = source.stat()
        data = _sidecar_bytes(source) if name in SIDECARS else None
        size = len(data) if data is not None else stat.st_size
        total += size
        sources.append((name, source, stat, data, size))
    if not any(row[0] == "meta/info.json" for row in sources):
        raise ValueError("dataset has no regular meta/info.json file")
    done = 0

    def advance(size):
        nonlocal done
        done += size
        if progress:
            progress(done, total)

    result = []
    for name, source, stat, data, size in sorted(sources):
        digest = hashlib.sha256(data).hexdigest() if data is not None else None
        if digest is None and cache:
            digest = cache.lookup(source, stat)
        if digest:
            advance(size)
        else:
            digest = _hash_file(source, advance)
            after = source.stat()
            if (after.st_size, after.st_mtime_ns) != (size, stat.st_mtime_ns):
                raise RuntimeError("dataset changed while hashing")
            if cache:
                cache.records[str(source)] = [size, stat.st_mtime_ns, digest]
        result.append(ManifestEntry(path=name, bytes=size, sha256=digest))
    return result


def content_digest(entries: list[ManifestEntry]) -> str:
    rows = (
        f"{e['path']}\0{e['bytes']}\0{e['sha256']}"
        for e in sorted(entries, key=lambda item: item["path"])
    )
    return hashlib.sha256("\n".join(rows).encode()).hexdigest()
