"""Merge closed datasets into a new one.

LeRobot writes the new dataset to a hidden folder; it gets its name only when it passes the check,
holds every episode in the expected order, and the originals are still what they were. The
originals are only read.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from armlab import (
    __version__,
    dataset_import,
    datasetmerge,
    datasets_tools,
    oscompat,
    recording,
)
from armlab.dataset_revision import commit_id, content_digest, manifest, transfer_history
from armlab.datasetmerge import Comparison
from armlab.hw import lerobot_compat
from armlab.transfer_files import MIXED, SOURCES, dataset_files

WORDS = {"real": "real", "sim": "simulated", "mock": "mock", None: "not recorded"}
MAX_TASKS = 5  # named in the new dataset's task; every episode keeps its own


@dataclass
class _Source:
    """One of the datasets, with a row and a source (None: nobody wrote it down) per episode."""

    dataset: datasetmerge.Dataset
    given: str | None
    rows: list[dict[str, Any]] = field(default_factory=list)
    sources: list[str | None] = field(default_factory=list)

    @property
    def source(self) -> str | None:
        return self.dataset.source or self.given


@dataclass
class Plan:
    """What a merge would do, and in ``problems`` ({"code", "message", "datasets"}) why it must
    not start although the datasets themselves fit together."""

    target: Path
    comparison: Comparison
    bytes: int = 0
    problems: list[dict[str, Any]] = field(default_factory=list)
    _parts: list[_Source] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.comparison.ok and not self.problems

    @property
    def reasons(self) -> list[str]:
        return [r["message"] for r in (*self.comparison.blockers, *self.problems)]

    @property
    def source(self) -> str | None:
        found = {s for part in self._parts for s in part.sources}
        return MIXED if len(found) > 1 else next(iter(found), None)

    @property
    def by_source(self) -> dict[str | None, dict[str, int]]:
        """Episodes and frames of each source: training picks frames, not episodes."""
        found: dict[str | None, dict[str, int]] = {}
        for part in self._parts:
            for index, source in enumerate(part.sources):
                count = found.setdefault(source, {"episodes": 0, "frames": 0})
                count["episodes"] += 1
                count["frames"] += part.dataset.lengths.get(index, 0)
        return found

    def summary(self) -> str | None:
        """How much of a mixed dataset is not real, or None for one source."""
        found = self.by_source
        total = sum(count["frames"] for count in found.values())
        if len(found) < 2 or not total:
            return None
        episodes = " + ".join(f"{count['episodes']} {WORDS[s]}" for s, count in found.items())
        shares = [
            f"{min(99, max(1, round(100 * count['frames'] / total)))}% of the frames are {WORDS[s]}"
            for s, count in found.items()
            if s != "real"
        ]
        return f"{episodes} episodes, {' and '.join(shares)}."

    def sidecar(self, digests: list[str]) -> dict[str, Any]:
        """arm-lab's record of the new dataset; ``digests`` are those of the originals."""
        rows: list[dict[str, Any]] = []
        origins: dict[str, dict[str, Any]] = {}
        for part, digest in zip(self._parts, digests, strict=True):
            d = part.dataset
            merged = d.side.get("merged")
            earlier = merged.get("sources") if isinstance(merged, dict) else None
            known = {
                s["digest"]: s
                for s in (earlier if isinstance(earlier, list) else [])
                if isinstance(s, dict) and isinstance(s.get("digest"), str)
            }
            for index, (row, source) in enumerate(zip(part.rows, part.sources, strict=True)):
                row = {**row, "index": len(rows)}
                if source is not None:
                    row["source"] = source
                first = row.get("from")
                if not (isinstance(first, dict) and first.get("digest") in known):
                    row["from"] = {"digest": digest, "episode": index}
                rows.append(row)
            used = {row["from"]["digest"] for row in rows}
            for key, entry in known.items():  # what was merged before keeps its first origin
                origins.setdefault(key, entry)
            if digest in used:
                origins.setdefault(digest, _origin(part, digest))
        sources = list(origins.values())
        tasks = list(dict.fromkeys(t for part in self._parts for t in part.dataset.tasks))
        side: dict[str, Any] = {
            "task": "; ".join(tasks[:MAX_TASKS]),
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "calibration": self._calibration(),
            "versions": {"agent": __version__, "lerobot": lerobot_compat.installed_version()},
            "episodes_saved": len(rows),
            "recording_status": "complete",
            "merged": {"sources": sources},
            "episodes": rows,
        }
        if self.source is not None:
            side["source"] = self.source
        scene = sources[0].get("sim") if sources else None
        if scene and all(s.get("sim") == scene for s in sources):
            side["sim"] = scene
        return side

    def _calibration(self) -> dict[str, Any]:
        arms = [p for p in self._parts if p.source not in ("sim", "mock")]
        # Without any arm the first scene's id stays: with nothing here, a model trained in
        # simulation would pass the calibration check of a real arm.
        for part in arms or self._parts:
            if part.dataset.calibration:
                return dict(part.dataset.side["calibration"])
        return {}


def _origin(part: _Source, digest: str) -> dict[str, Any]:
    d = part.dataset
    hub = transfer_history(d.path, side=d.side).get("hub")
    uploaded = isinstance(hub, dict) and hub.get("verified") is True and hub.get("digest") == digest
    entry = {
        "name": d.path.resolve().name,
        "digest": digest,
        "hub_revision": commit_id(hub.get("revision")) if uploaded else None,
        "episodes": len(part.rows),
        "source": part.source,
    }
    if isinstance(d.side.get("sim"), dict):
        entry["sim"] = d.side["sim"]
    if isinstance(d.side.get("imported"), dict):  # somebody else's: keeps its license
        entry["imported"] = d.side["imported"]
    return entry


def plan(
    paths: list[Path],
    write_root: Path,
    name: str | None,
    given: list[str | None] | None = None,
) -> Plan:
    """Check a merge without writing anything. ``given`` is where the datasets that do not say it
    themselves were recorded, in the order of ``paths``. Without a ``name`` only the datasets are
    checked. ValueError for a name that cannot be used; CompareError and ImportError as in
    ``datasetmerge.compare``."""
    root = Path(write_root).expanduser().resolve()
    if name is not None:
        dataset_import.check_target(root, name)
    given = given or [None] * len(paths)
    if len(given) != len(paths) or any(g not in (None, *SOURCES) for g in given):
        raise ValueError("a source is real, sim or mock")
    datasets, comparison = datasetmerge.inspect(paths)
    result = Plan(root / (name or ""), comparison)
    result._parts = [_Source(d, g) for d, g in zip(datasets, given, strict=True)]
    for part in result._parts:
        _read_rows(part, result.problems)
    _check_sources(result)
    _check_calibration(result)
    if problem := lerobot_compat.problem(lerobot_compat.installed_version()):
        result.problems.append({"code": "lerobot", "message": problem, "datasets": []})
    if comparison.ok:
        result.bytes = sum(sum(dataset_files(Path(p)).values()) for p in paths)
        free = recording.free_bytes(root)
        need = result.bytes + recording.DISK_MARGIN_BYTES
        if free is not None and free < need:
            text = f"Not enough disk space: {free / 1e9:.1f} GB free, {need / 1e9:.1f} GB needed."
            result.problems.append({"code": "disk", "message": text, "datasets": []})
    return result


def _read_rows(part: _Source, problems: list[dict]) -> None:
    d = part.dataset
    noted = {}
    episodes = d.side.get("episodes")
    for row in episodes if isinstance(episodes, list) else []:
        if isinstance(row, dict) and type(row.get("index")) is int:
            noted[row["index"]] = row
    part.rows = [dict(noted.get(i, {})) for i in range(d.episodes or 0)]
    for row in part.rows:
        own = row.pop("source", None)
        own = own if isinstance(own, str) and own in SOURCES else None
        part.sources.append(own or (None if d.source == MIXED else part.source))
    if part.given and d.source and d.source != part.given:
        text = f"{d.name} was recorded as {d.source}, not {part.given}."
        problems.append({"code": "source_conflict", "message": text, "datasets": [d.name]})
    if d.source == MIXED and None in part.sources:
        text = f"{d.name} mixes several sources but does not say which episode is from which."
        problems.append({"code": "source_unreadable", "message": text, "datasets": [d.name]})


def _check_sources(result: Plan) -> None:
    """Either every episode says where it was recorded or none does: nothing is guessed."""
    unknown = [
        p.dataset.name for p in result._parts if p.dataset.source != MIXED and None in p.sources
    ]
    if unknown and any(s is not None for p in result._parts for s in p.sources):
        text = (
            f"The source of {', '.join(unknown)} is not recorded, but that of other episodes is: "
            "say whether it is real, sim or mock."
        )
        result.problems.append({"code": "source_needed", "message": text, "datasets": unknown})


def _check_calibration(result: Plan) -> None:
    """A model of a mixed dataset is checked against the real arm's calibration before it runs."""
    unknown = [
        p.dataset.name
        for p in result._parts
        if p.source in ("real", MIXED) and not p.dataset.calibration
    ]
    if unknown and result.source == MIXED:
        text = (
            f"The follower calibration of {', '.join(unknown)} is not recorded. Real and simulated "
            "episodes can only be mixed when it is."
        )
        result.problems.append({"code": "calibration_needed", "message": text, "datasets": unknown})


def _digest(path: Path) -> str:
    try:
        return content_digest(manifest(path))  # no cache: every byte is read
    except (OSError, RuntimeError, ValueError) as exc:
        raise RuntimeError(f"{path.name} cannot be read: {exc}") from exc


def run(params: dict, ctx) -> dict:
    paths = [Path(p) for p in params["paths"]]
    for path, expected in zip(paths, params.get("dataset_ids") or [], strict=False):
        recording.verify_dataset(path, expected)
    root, name = Path(params["write_root"]).expanduser().resolve(), params["name"]
    dataset_import.check_target(root, name)
    ctx.progress(None, "checking")
    before = [_digest(path) for path in paths]
    todo = plan(paths, root, name, params.get("given"))
    if not todo.ok:
        raise RuntimeError(" ".join(todo.reasons))
    expected = [digest for part in todo._parts for digest in (part.dataset.prints or {}).values()]

    target = root / f".edit-{name}"
    root.mkdir(parents=True, exist_ok=True)
    shutil.rmtree(target, ignore_errors=True)  # left by a cancelled run
    if os.path.lexists(target):
        raise RuntimeError(f"{target} is in the way; remove it")
    try:
        ctx.progress(None, f"copying {todo.comparison.episodes} episodes")
        lerobot_compat.merge_datasets(paths, f"local/{name}", target)
        recording.write_sidecar(target, todo.sidecar(before))
        datasets_tools.persist(target, since=0)

        ctx.progress(None, "checking the result")
        report = datasets_tools.validate(target)
        if not report.ok:
            raise RuntimeError(f"the merged dataset failed its check: {report.problems[0]}")
        if all(part.dataset.prints is not None for part in todo._parts):
            if list(datasetmerge.episode_prints(target).values()) != expected:
                raise RuntimeError("the merged dataset does not hold the episodes in their order")
        ctx.progress(None, "checking the originals")
        for path, digest in zip(paths, before, strict=True):
            if _digest(path) != digest:
                raise RuntimeError(f"{path.name} changed while it was being merged")
        begin_commit = getattr(ctx, "begin_commit", None)
        if begin_commit is not None:
            begin_commit()
        dataset_import.check_target(root, name)  # a rename would replace an empty folder
        target.rename(root / name)
    except BaseException:
        shutil.rmtree(target, ignore_errors=True)  # a copy; the originals are untouched
        raise
    return {
        "name": name,
        "episodes": todo.comparison.episodes,
        "frames": todo.comparison.frames,
    }


def check(params: dict) -> dict:
    """What the panel shows of ``plan`` before there is a name. ``ask`` holds the ids of the
    datasets whose source only the user can tell."""
    ids = params["dataset_ids"]
    todo = plan([Path(p) for p in params["paths"]], params["write_root"], None, params["given"])
    names = [d.name for d in todo.comparison.datasets]
    needed = [p for p in todo.problems if p["code"] == "source_needed"]
    unknown = {name for p in needed for name in p["datasets"]}
    return {
        "ok": todo.ok,
        "episodes": todo.comparison.episodes,
        "frames": todo.comparison.frames,
        "blockers": [b["message"] for b in todo.comparison.blockers],
        "warnings": [  # an unknown source is a question here
            w["message"] for w in todo.comparison.warnings if w["code"] != "source_unknown"
        ],
        "problems": [p["message"] for p in todo.problems if p not in needed],
        "ask": [i for i, name in zip(ids, names, strict=True) if name in unknown],
        "by_source": {s or "unknown": n for s, n in todo.by_source.items()},
        "summary": None if needed or not todo.comparison.ok else todo.summary(),
        "bytes": todo.bytes,
    }


def main() -> None:
    """``check`` for the panel: the request on stdin, the answer in the last line of stdout."""
    oscompat.lower_process_priority()
    try:
        answer = {"plan": check(json.load(sys.stdin))}
    except ImportError as exc:
        answer = {"missing": str(exc)}
    except (ValueError, OSError) as exc:
        answer = {"error": str(exc)}
    print("\n" + json.dumps(answer), flush=True)


if __name__ == "__main__":
    main()
