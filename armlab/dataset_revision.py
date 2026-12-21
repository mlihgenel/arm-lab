"""Content identity of the restricted transfer payload."""

from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Literal, TypedDict

from armlab import oscompat, paths
from armlab.recording import SIDECAR, read_sidecar, update_sidecar
from armlab.transfer_files import SIDECARS, _sidecar_bytes, _sources, sidecar_payload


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
        self._new = {}  # hashed by this one: all that save() may change

    @classmethod
    def load(cls, *, rehash=False):
        cache = cls()
        if not rehash:
            cache.records = _read_dict(cache.path)
        return cache

    def store(self, path, size, mtime_ns, digest):
        self.records[str(path)] = self._new[str(path)] = [size, mtime_ns, digest]

    def save(self):
        """Add the new hashes to the file: a job or the agent may have written others meanwhile."""
        if self._new:
            records = {**_read_dict(self.path), **self._new}
            oscompat.atomic_write_text(self.path, json.dumps(records), durable=False)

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
    if read_sidecar(path).get("recording_status") in ("in_progress", "incomplete"):
        raise RuntimeError("the dataset was not completed")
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
                cache.store(source, size, stat.st_mtime_ns, digest)
        result.append(ManifestEntry(path=name, bytes=size, sha256=digest))
    return result


def content_digest(entries: list[ManifestEntry]) -> str:
    rows = (
        f"{e['path']}\0{e['bytes']}\0{e['sha256']}"
        for e in sorted(entries, key=lambda item: item["path"])
    )
    return hashlib.sha256("\n".join(rows).encode()).hexdigest()


def _state_file(path: Path) -> Path:
    path = path.resolve()
    suffix = hashlib.sha256(os.fsencode(path)).hexdigest()[:8]
    return paths.state_dir() / "revisions" / f"{path.name}-{suffix}.json"


def history_file(path: Path) -> Path:
    return _state_file(path).with_suffix(".transfers.json")


def transfer_history(path: Path, *, side=None) -> dict:
    if side is None:
        side = read_sidecar(path)
    stored = _read_dict(history_file(path))
    return {
        key: stored.get(key, side.get(key))
        for key in ("hub", "transfers")
        if key in side or key in stored
    }


def cached_manifest(path: Path, *, staged: Path | None = None):
    """Cache source names only. Reuse hashes for hard links, never for separate staged copies."""
    cache = HashCache.load()
    if staged is None:
        entries = manifest(path, cache=cache)
    else:
        path = path.resolve()
        staged = staged.resolve()
        temporary = HashCache()
        for source, name in _sources(staged):
            original = path / name
            if name not in SIDECARS and source.samefile(original):
                temporary.records[str(source)] = cache.records.get(str(original))
        entries = manifest(staged, cache=temporary)
        for entry in entries:
            name = entry["path"]
            if name in SIDECARS:
                continue
            original = path / name
            stat = original.stat()
            # Metadata may be copied, not linked. Confirm it before caching its source.
            if not (staged / name).samefile(original):
                current = cache.lookup(original, stat) or _hash_file(original, lambda _: None)
                if current != entry["sha256"]:
                    raise RuntimeError("dataset changed while staging")
            cache.store(original, stat.st_size, stat.st_mtime_ns, entry["sha256"])
    cache.save()
    return entries


def writable_sidecar(path: Path) -> bool:
    side = path / "meta" / SIDECAR
    return side.is_file() and all(os.access(p, os.W_OK) for p in (path, side.parent, side))


def record_revision(path: Path, entries: list[ManifestEntry]) -> dict:
    """Caller holds the dataset lock throughout hashing and recording."""
    result = dict(
        digest=content_digest(entries),
        files=len(entries),
        bytes=sum(e["bytes"] for e in entries),
        computed_at=datetime.now().isoformat(timespec="seconds"),
    )
    if writable_sidecar(path):
        try:
            update_sidecar(path, lambda side: side.update(revision=result))
            return result
        except PermissionError:
            pass
    oscompat.atomic_write_text(_state_file(path), json.dumps(result))
    return result


def read_revision(path: Path) -> dict | None:
    value = read_sidecar(path).get("revision")
    if isinstance(value, dict) and value.get("digest"):
        return value
    return _read_dict(_state_file(path)) or None


def local_status(path: Path, *, entries=None) -> Literal["local_changes", "uploaded", "unverified"]:
    hub = transfer_history(path).get("hub")
    if not isinstance(hub, dict) or hub.get("verified") is not True or not hub.get("digest"):
        return "unverified"
    if entries is None:
        from armlab.jobs import lock_dataset

        with lock_dataset(path):
            return local_status(path, entries=manifest(path))
    return "uploaded" if content_digest(entries) == hub["digest"] else "local_changes"


def quick_status(
    path: Path, *, side=None, hub=None, cache=None
) -> Literal["local_changes", "uploaded", "unverified"]:
    """Reuse listing metadata and cached hashes. Never open data shards or videos."""
    if side is None:
        side = read_sidecar(path)
    if hub is None:
        hub = transfer_history(path, side=side).get("hub")
    if not isinstance(hub, dict) or hub.get("verified") is not True or not hub.get("digest"):
        return "unverified"
    if side.get("recording_status") in ("in_progress", "incomplete"):
        return "unverified"
    cache = cache or HashCache.load()
    entries = []
    missing = False
    seen_side = False
    try:
        for source, name in _sources(path.resolve()):
            if name in SIDECARS:
                # History updates change the sidecar timestamp, not the exported metadata.
                if seen_side:
                    return "unverified"
                seen_side = True
                data = sidecar_payload(side)
                size = len(data)
                digest = hashlib.sha256(data).hexdigest()
            else:
                stat = source.stat()
                size = stat.st_size
                digest = cache.lookup(source, stat)
                if digest is None:
                    if str(source) in cache.records:
                        return "local_changes"
                    missing = True
            entries.append(ManifestEntry(path=name, bytes=size, sha256=digest or ""))
    except (OSError, ValueError, RuntimeError):
        return "unverified"
    if hub.get("files", len(entries)) != len(entries):
        return "local_changes"
    if missing or not entries:
        return "unverified"
    return "uploaded" if content_digest(entries) == hub["digest"] else "local_changes"


def commit_id(value: object) -> str | None:
    """``value`` when it is a full Hub commit ID, else None (a branch, a tag, a damaged record)."""
    return value if isinstance(value, str) and re.fullmatch("[0-9a-f]{40}", value) else None


def last_hub_check(hub: dict) -> dict | None:
    check = hub.get("last_check")
    if not isinstance(check, dict) or check.get("state") not in (
        "hub_verified",
        "hub_differs",
        "unreachable",
        "no_login",
        "unverified",
    ):
        return None
    try:
        when = datetime.fromisoformat(check["checked_at"])
    except (KeyError, ValueError, TypeError):
        return None
    return {"state": check["state"], "checked_at": when.isoformat(timespec="seconds")}
