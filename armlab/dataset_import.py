"""Review a dataset, then validate a private copy before publishing it."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from armlab import datasets_tools, recording, training
from armlab.jobs import import_stage, now
from armlab.transfer_files import METADATA, PAYLOAD, SIDECARS, merged_record

CHANGED = "The folder changed while it was copied."
TAKEN = "A dataset with this name already exists."


@dataclass(frozen=True)
class Source:
    kind: Literal["folder", "hub"]
    path: Path | None = None
    repo_id: str | None = None
    revision: str | None = None


def _known(name):
    return name in METADATA or name in SIDECARS or bool(PAYLOAD.fullmatch(name))


def _inside(path, root):
    resolved = path.resolve(strict=True)
    if not resolved.is_relative_to(root):
        raise ValueError("A link points outside this folder. Use the Hugging Face source instead.")
    return resolved


def _inventory(root):
    files = {}
    skipped = 0

    def visit(folder, parents):
        nonlocal skipped
        for path in folder.iterdir():
            if folder == root and path.name not in ("meta", "data", "videos"):
                skipped += 1
                continue
            actual = _inside(path, root)
            if actual.is_dir():
                if actual in parents:
                    raise ValueError("A folder link forms a loop.")
                visit(path, parents | {actual})
                continue
            name = path.relative_to(root).as_posix()
            if not _known(name) or not actual.is_file():
                skipped += 1
                continue
            stat = actual.stat()
            files[name] = (stat.st_size, stat.st_mtime_ns, str(actual))

    visit(root, {root})
    return files, skipped


def _digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def _info(raw):
    info = json.loads(raw)
    if not isinstance(info, dict):
        raise ValueError("Invalid dataset metadata.")
    version = info.get("codebase_version")
    if version != "v3.0":
        if isinstance(version, str) and re.fullmatch(r"v2[.][0-9]+", version):
            raise ValueError(f"This dataset uses LeRobot {version}. Convert it with LeRobot first.")
        raise ValueError("Choose a LeRobot v3.0 dataset.")
    if not all(
        type(info.get(k)) is int and info[k] > 0 for k in ("total_frames", "total_episodes", "fps")
    ):
        raise ValueError("The dataset is empty or damaged.")
    # Validation opens files named by these untrusted templates.
    for key in ("data_path", "video_path"):
        template = info.get(key)
        if template is None:
            continue
        if (
            not isinstance(template, str)
            or not re.fullmatch(
                r"(?:[a-zA-Z0-9_./-]|\{(?:chunk_index|file_index)(?::0?[1-9]d)?\}|\{video_key\})+",
                template,
            )
            or not PAYLOAD.fullmatch(
                template.format(chunk_index=0, file_index=0, video_key="camera")
            )
        ):
            raise ValueError("Unsupported dataset file layout.")
    features = info.get("features", {})
    if not isinstance(features, dict) or any(
        not isinstance(v, dict)
        or (v.get("dtype") == "video" and not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*", k))
        for k, v in features.items()
    ):
        raise ValueError("Invalid dataset features.")
    return info


def _taken(path):
    return path.exists() or path.is_symlink()


def _plan(root, name, info, sizes, skipped, approval, tasks=()):
    name = re.sub("[^a-z0-9_-]+", "-", name.lower()).strip("-_")[:64] or "dataset"
    free = not _taken(root / name)
    candidate = name
    n = 1
    while _taken(root / candidate):
        n += 1
        suffix = f"-{n}"
        candidate = name[: 64 - len(suffix)] + suffix
    size = sum(sizes.values())
    problem = recording.disk_shortfall(root, size + 2**30)
    cams = []
    for key, val in info.get("features", {}).items():
        if val.get("dtype") in ("video", "image"):
            shape = val.get("shape")
            h, w = shape[:2] if isinstance(shape, list) and len(shape) >= 2 else (None, None)
            cams.append(dict(name=key.removeprefix("observation.images."), width=w, height=h))
    tasks = [t[:200] for t in tasks if isinstance(t, str)]
    robot = info.get("robot_type")
    warnings = []
    if robot and robot not in ("so101_follower", "so101", "mock"):
        warnings.append(
            f"Recorded with another robot: {robot}. "
            "A model trained on this will not fit your arm unless the joints match."
        )
    return dict(
        name=candidate,
        name_free=free,
        episodes=info["total_episodes"],
        frames=info["total_frames"],
        fps=info["fps"],
        duration_s=info["total_frames"] / info["fps"],
        robot_type=robot,
        cameras=cams,
        tasks=list(tasks[:5]),
        tasks_more=max(0, len(tasks) - 5),
        files=len(sizes),
        skipped=skipped,
        bytes=size,
        free_bytes=recording.free_bytes(root),
        license=None,
        private=None,
        revision=None,
        problems=[problem] if problem else [],
        warnings=warnings,
        training_problems=training.dataset_problems(info),
        approval=approval,
    )


def _tasks(path):
    if (path / "meta/tasks.parquet").is_file():
        try:
            import pyarrow.parquet as pq

            table = pq.ParquetFile(path / "meta/tasks.parquet").read()
            for column in ("task", "__index_level_0__"):
                if column in table.column_names:
                    return table.column(column).to_pylist()
        except (ImportError, OSError, ValueError):
            pass
    task = recording.read_sidecar(path).get("task")
    return [task] if isinstance(task, str) and task else []


def _folder(src, root, read_roots):
    if src.is_file() and src.suffix.lower() == ".zip":
        raise ValueError("Unpack the archive first.")
    if src.is_relative_to(root) or any(
        src.is_relative_to(Path(r).expanduser().resolve()) for r in read_roots
    ):
        raise ValueError("This dataset is already in the list.")
    if root.is_relative_to(src):
        raise ValueError("The destination is inside the source folder.")
    try:
        meta = _inside(src / "meta/info.json", src)
    except (FileNotFoundError, NotADirectoryError):
        raise ValueError("Choose the folder containing meta/info.json.") from None
    if not meta.is_file():
        raise ValueError("Choose the folder containing meta/info.json.")
    info = _info(meta.read_bytes())
    files, skipped = _inventory(src)
    approval = _digest([str(src), files])
    return _plan(
        root, src.name, info, {k: v[0] for k, v in files.items()}, skipped, approval, _tasks(src)
    ), files


def inspect(source: Source, write_root: Path, *, read_roots=()) -> dict:
    if source.kind == "hub":
        from armlab.jobs.import_hub import review

        return review(source, write_root)[0]
    if source.kind != "folder" or source.path is None:
        raise ValueError("Choose a folder.")
    return _folder(source.path.resolve(strict=True), write_root.resolve(), read_roots)[0]


def check_target(root, name):
    if not isinstance(name, str) or not recording.NAME_RE.fullmatch(name):
        raise ValueError("Invalid dataset name.")
    if _taken(root / name):
        raise ValueError(TAKEN)


def _copy(src, stage, files, total, ctx):
    copied = 0
    for name, (size, mtime, actual) in files.items():
        dst = stage / name
        dst.parent.mkdir(parents=True, exist_ok=True)
        path = _inside(src / name, src)
        if str(path) != actual:
            raise ValueError(CHANGED)
        with path.open("rb") as source, dst.open("xb") as target:
            stat = os.fstat(source.fileno())
            if (stat.st_size, stat.st_mtime_ns) != (size, mtime):
                raise ValueError(CHANGED)
            while block := source.read(1024 * 1024):
                target.write(block)
                copied += len(block)
                ctx.progress(min(1, copied / total), "copying")
                if target.tell() > size:
                    raise ValueError(CHANGED)
    if _inventory(src)[0] != files:
        raise ValueError(CHANGED)


def _validate(stage, plan, params):
    old = recording.read_sidecar(stage)
    at = now()
    kept = ("task", "source", "sim", "created_at", "calibration", "versions")
    side = {k: old[k] for k in kept if k in old}
    if recording.dataset_source(old) is None:
        side.pop("source", None)  # written by who knows what
    side.setdefault("created_at", at)
    side.setdefault("task", next(iter(plan["tasks"]), ""))
    side.update(
        episodes_saved=plan["episodes"],
        recording_status="complete",
        imported=dict(source="hub" if plan["revision"] else "folder", at=at),
    )
    side.update(merged_record(old))
    if plan["revision"]:
        side["imported"].update(
            repo_id=params["repo_id"], revision=plan["revision"], license=plan["license"]
        )
    (stage / "meta/robotlab.json").unlink(missing_ok=True)
    recording.write_sidecar(stage, side)
    try:
        report = datasets_tools.validate(stage)
    except Exception as exc:
        raise ValueError("The dataset is damaged.") from exc
    if not report.ok:
        raise ValueError(f"The dataset is damaged: {report.problems[0]}")


def _publish(params, ctx, plan, copy):
    root = Path(params["write_root"]).resolve()
    name = params["name"]
    check_target(root, name)
    if plan["approval"] != params["approval"]:
        raise ValueError("The source changed. Review it again.")
    if plan["problems"]:
        raise ValueError(plan["problems"][0])
    job_id = ctx.record["id"]
    stage = import_stage.location(root, job_id)
    stage.mkdir(mode=0o700, parents=True)
    try:
        verified = copy(stage)
        ctx.progress(None, "checking")
        _info((stage / "meta/info.json").read_bytes())
        _validate(stage, plan, params)
        if verified:
            from armlab.jobs.import_hub import record_verified

            record_verified(stage, root / name, params, plan)
        check_target(root, name)
        ctx.begin_commit()
        os.rename(stage, root / name)
        return {"name": name, "episodes": plan["episodes"], "verified": bool(verified)}
    finally:
        import_stage.remove(stage, root, job_id)


def run_folder(params, ctx, *, read_roots=()):
    src = Path(params["path"]).resolve(strict=True)
    plan, files = _folder(src, Path(params["write_root"]).resolve(), read_roots)
    return _publish(params, ctx, plan, lambda stage: _copy(src, stage, files, plan["bytes"], ctx))


def allowed_roots(device):
    roots = [Path.home()]
    if sys.platform == "darwin":
        roots.extend(Path("/Volumes").glob("*"))
    elif os.name == "nt":
        roots.extend(Path(f"{c}:/") for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ")
    else:
        for pattern in ("media/*/*", "run/media/*/*", "mnt/*"):
            roots.extend(Path("/").glob(pattern))
    # A mount shortcut must not expand authority through a symlink.
    allowed = []
    for root in roots:
        try:
            if root.is_dir() and (root == Path.home() or root.absolute() == root.resolve()):
                allowed.append(root.resolve())
        except (OSError, RuntimeError):
            continue
    if device:
        cfg = device.datasets
        allowed.extend(Path(p).expanduser().resolve() for p in (cfg.write_root, *cfg.read_roots))
    return list(dict.fromkeys(allowed))


class OutsideRoots(PermissionError):
    """The selected path is outside the operator's allowed folders."""


def permitted(path, roots):
    try:
        path = path.expanduser().resolve()
    except RuntimeError:
        raise PermissionError from None
    if not any(path.is_relative_to(root) for root in roots):
        raise OutsideRoots
    return path


def list_folders(path, roots):
    home = Path.home()
    cache = Path(os.environ.get("HF_LEROBOT_HOME") or home / ".cache/huggingface/lerobot")
    current = permitted(path or home, roots)
    shortcuts = []
    for p in [*roots, cache]:
        try:
            resolved = permitted(p, roots)
            if resolved.is_dir():
                name = "Home" if p == home else "LeRobot" if p == cache else p.name or p.anchor
                shortcuts.append(dict(name=name, path=str(resolved)))
        except (OSError, RuntimeError):
            continue
    folders = []
    for child in current.iterdir():
        if child.name.startswith("."):
            continue
        try:
            target = permitted(child, roots)
            if not target.is_dir():
                continue
            try:
                dataset = permitted(target / "meta/info.json", roots).is_file()
            except PermissionError:
                dataset = False
            folders.append(dict(name=child.name, path=str(target), dataset=dataset))
            if len(folders) > 500:
                break
        except (OSError, RuntimeError):
            continue
    parent = current.parent
    up = parent != current and any(parent.is_relative_to(root) for root in roots)
    return dict(
        path=str(current),
        parent=str(parent) if up else None,
        shortcuts=shortcuts,
        folders=sorted(folders[:500], key=lambda row: row["name"].casefold()),
        truncated=len(folders) > 500,
    )


def run_hub(params, ctx):
    from armlab.jobs.import_hub import run

    return run(params, ctx)
