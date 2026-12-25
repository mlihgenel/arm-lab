"""``armlab dataset``: list, check, compare, repair, delete and restore recorded datasets."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path

from armlab.jobs import DatasetBusy, lock_dataset


def add_arguments(p: argparse.ArgumentParser) -> None:
    sub = p.add_subparsers(dest="action", metavar="<action>", required=True)
    s = sub.add_parser("import", help="review and add a LeRobot v3.0 dataset")
    choice = s.add_mutually_exclusive_group(required=True)
    choice.add_argument("folder", nargs="?", help="the dataset's folder on this computer")
    choice.add_argument("--hub", metavar="USER/NAME", help="or a dataset on Hugging Face")
    s.add_argument("--revision", help="Hub branch, tag or commit")
    s.add_argument("--name", help="name for the local copy")
    s.add_argument("--yes", action="store_true", help="accept the preview without prompting")
    s.add_argument("--device", help="device name or YAML path")
    s = sub.add_parser("list", help="show the datasets of a device")
    s.add_argument("--device", default=None, help="device name or YAML path")
    s = sub.add_parser("validate", help="check that a dataset is complete and consistent")
    s.add_argument("dataset", help="dataset name (in the device's dataset folder) or path")
    s.add_argument("--device", default=None, help="device name or YAML path")
    s = sub.add_parser("compare", help="say whether datasets can be merged, and why not")
    s.add_argument("dataset", help="dataset name (in the device's dataset folder) or path")
    s.add_argument("others", nargs="+", metavar="dataset", help="one or more to compare it with")
    s.add_argument("--device", default=None, help="device name or YAML path")
    s.add_argument("--json", action="store_true", help="print machine-readable output")
    s = sub.add_parser("merge", help="make one new dataset of several; they stay as they are")
    s.add_argument("dataset", help="dataset name (in the device's dataset folder) or path")
    s.add_argument("others", nargs="+", metavar="dataset", help="one or more to merge it with")
    s.add_argument("--output", required=True, metavar="NAME", help="name of the new dataset")
    s.add_argument(
        "--source",
        action="append",
        default=[],
        metavar="NAME=SOURCE",
        help="where a dataset that does not say so was recorded: real, sim or mock",
    )
    s.add_argument("--dry-run", action="store_true", help="only show what would be made")
    s.add_argument("--device", default=None, help="device name or YAML path")
    s.add_argument("--json", action="store_true", help="print machine-readable output")
    s = sub.add_parser("repair", help="make a dataset loadable after a crash or power cut")
    s.add_argument("dataset", help="dataset name (in the device's dataset folder) or path")
    s.add_argument("--dry-run", action="store_true", help="only report what would change")
    s.add_argument("--device", default=None, help="device name or YAML path")
    s = sub.add_parser("revision", help="compute the dataset digest and local upload status")
    s.add_argument("dataset", help="dataset name or path")
    s.add_argument("--device", default=None, help="device name or YAML path")
    s.add_argument("--rehash", action="store_true", help="ignore cached file hashes")
    s.add_argument("--json", action="store_true", help="print machine-readable output")
    _add_trash_actions(sub)


def _add_trash_actions(sub) -> None:
    delete = sub.add_parser("delete", help="move a dataset to the trash")
    delete.add_argument("dataset", help="dataset name")
    restore = sub.add_parser("restore", help="bring a dataset back from the trash")
    restore.add_argument("dataset", nargs="?", help="entry in the trash; without it, list them")
    empty = sub.add_parser("empty-trash", help="delete the trashed datasets for good")
    empty.add_argument("--yes", action="store_true", help="do not ask")
    for parser in (delete, restore, empty):
        parser.add_argument("--device", default=None, help="device name or YAML path")


def _device(name: str | None):
    from pydantic import ValidationError

    from armlab import paths
    from armlab.config import load_device

    entry = paths.resolve_device(name)
    try:
        return load_device(entry.path)
    except (ValidationError, ValueError, OSError) as exc:  # yaml errors are ValueErrors
        raise paths.DeviceNotFound(f"device file {entry.path} is not usable: {exc}") from exc


def _list(args: argparse.Namespace) -> int:
    from armlab.recording import list_datasets

    cfg = _device(args.device)
    rows = list_datasets(cfg.datasets.write_root, cfg.datasets.read_roots)
    if not rows:
        print(f"No datasets in {Path(cfg.datasets.write_root).expanduser()}.")
        return 0
    width = max(len(r["name"]) for r in rows)
    for r in rows:
        status = r["recording_status"] or ""
        episodes = "?" if r["episodes"] is None else r["episodes"]
        frames = "?" if r["frames"] is None else r["frames"]
        print(f"{r['name']:<{width}}  {episodes:>4} episodes  {frames:>7} frames  {status}")
    return 0


class AgentSilent(Exception):
    """An agent is running but did not say whether it is recording."""


def _unfinished(path: Path) -> bool:
    """Not known to be closed: only a dataset that says it is complete is safe to touch while the
    agent does not answer (an unreadable or missing sidecar does not say so)."""
    from armlab.recording import read_sidecar

    return read_sidecar(path).get("recording_status") not in ("complete", "repaired")


def _agent_status(args: argparse.Namespace) -> dict:
    """What a running agent is doing, empty without one. AgentSilent if the agent runs but does
    not answer, so that "no answer" is never taken for "not recording"."""
    from armlab import paths
    from armlab.cli import daemon

    info = daemon._read_pid()
    try:
        cfg = _device(args.device)
    except (paths.DeviceNotFound, ValueError):
        if info:
            # A device file that cannot be read says nothing about whether the agent that is
            # running records this dataset.
            raise AgentSilent from None
        return {}
    snap = daemon.status_json(int(info["port"]) if info else cfg.server.port, timeout=1.0)
    if snap is None and info:
        raise AgentSilent
    return snap or {}


def _recording_path(args: argparse.Namespace) -> Path | None:
    """The dataset a running agent is recording right now, if any. AgentSilent as above."""
    name = (_agent_status(args).get("job") or {}).get("dataset")
    if not name:
        return None
    return (Path(_device(args.device).datasets.write_root).expanduser() / name).resolve()


def _same_path(a: Path | None, b: Path) -> bool:
    """Folders on macOS and Windows ignore case, so DEMO and demo are one dataset."""
    return a is not None and str(a).casefold() == str(b).casefold()


def _closed_dataset(args: argparse.Namespace) -> Path | None:
    """The dataset named on the command line, unless it is missing or being recorded."""
    from armlab import paths

    path = Path(args.dataset).expanduser()
    if not (path / "meta").is_dir():
        try:
            path = Path(_device(args.device).datasets.write_root).expanduser() / args.dataset
        except (paths.DeviceNotFound, ValueError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return None
    if not (path / "meta").is_dir():
        print(f"error: no dataset at {path}", file=sys.stderr)
        return None
    try:
        recording_now = _same_path(_recording_path(args), path.resolve())
    except AgentSilent:
        # No answer is not "not recording": an unfinished dataset may be the one being written.
        recording_now = _unfinished(path)
    if recording_now:
        print("error: the agent is recording this dataset; stop it first", file=sys.stderr)
        return None
    return path


def _recording_in_lock(args: argparse.Namespace, path: Path) -> bool:
    """Asked again with the dataset's lock held: a recording that was just being opened when
    ``_closed_dataset`` looked is in the status by now (and holds the lock itself until then)."""
    try:
        recording_now = _same_path(_recording_path(args), path.resolve())
    except AgentSilent:
        recording_now = _unfinished(path)
    if recording_now:
        print("error: the agent is recording this dataset; stop it first", file=sys.stderr)
    return recording_now


def _revision(args: argparse.Namespace) -> int:
    import json

    from armlab import dataset_revision as rev

    path = _closed_dataset(args)
    if path is None:
        return 2
    try:
        with lock_dataset(path):
            if _recording_in_lock(args, path):
                return 2
            cache = rev.HashCache.load(rehash=args.rehash)
            entries = rev.manifest(path, cache=cache)
            cache.save()
            result = rev.record_revision(path, entries)
            result["status"] = rev.local_status(path, entries=entries)
    except (DatasetBusy, RuntimeError, OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result) if args.json else f"{result['digest']}  {result['status']}")
    return 0


def _validate(args: argparse.Namespace) -> int:
    from armlab.datasets_tools import validate

    path = _closed_dataset(args)
    if path is None:
        return 2
    try:
        with lock_dataset(path):
            if _recording_in_lock(args, path):
                return 2
            report = validate(path)
    except DatasetBusy as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2  # "busy" is not "problems found" (1): scripts must tell them apart
    except ImportError as exc:
        print(f"error: checking needs LeRobot's packages ({exc})", file=sys.stderr)
        return 2
    print(f"{path}\n{report.episodes} episode(s): {'OK' if report.ok else 'problems found'}")
    for problem in report.problems:
        print(f"  {problem}")
    for warning in report.warnings:
        print(f"  Warning: {warning}")
    return 0 if report.ok else 1


@contextmanager
def _lock_all(paths: list[Path], new: Path | None = None) -> Iterator[None]:
    """Hold every dataset, in an order that does not depend on the command line, and the name of a
    ``new`` one. The lock goes by folder name, so two folders with one name share it."""
    from armlab.jobs import same_name
    from armlab.recording import dataset_id

    ordered = {same_name(p.resolve().name): p for p in sorted(paths, key=dataset_id)}
    if new is not None:
        ordered.setdefault(same_name(new.name), new)
    with ExitStack() as held:
        for path in ordered.values():
            held.enter_context(lock_dataset(path))
        yield


def _compare(args: argparse.Namespace) -> int:
    import json

    from armlab import datasetmerge

    names = [args.dataset, *args.others]
    each = [argparse.Namespace(**{**vars(args), "dataset": name}) for name in names]
    paths = [_closed_dataset(one) for one in each]  # all of them, to name every missing one
    if None in paths:
        return 2
    try:
        with _lock_all(paths):
            if any(_recording_in_lock(args, path) for path in paths):
                return 2
            result = datasetmerge.compare(paths)
    except (DatasetBusy, datasetmerge.CompareError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except ImportError as exc:
        print(f"error: comparing needs LeRobot's packages ({exc})", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(result.to_dict()))
    else:
        _print_comparison(result)
    return 0 if result.ok else 1


def _print_comparison(result) -> None:
    def text(value) -> str:
        return "?" if value is None else str(value)

    rows = result.datasets
    name, episodes, frames = (
        max(len(text(getattr(d, key))) for d in rows) for key in ("name", "episodes", "frames")
    )
    for d in rows:
        cameras = ", ".join(f"{camera} {size}" for camera, size in d.cameras.items())
        print(
            f"{d.name:<{name}}  {text(d.episodes):>{episodes}} episodes  "
            f"{text(d.frames):>{frames}} frames  {text(d.fps)} fps  "
            f"{cameras or 'no camera'}  {d.source or 'not recorded'}"
        )
    print()
    if result.ok:
        print(f"These datasets can be merged: {result.episodes} episodes, {result.frames} frames.")
    else:
        print("These datasets cannot be merged:")
    for blocker in result.blockers:
        print(f"  {blocker['message']}")
    for warning in result.warnings:
        print(f"  Warning: {warning['message']}")


def _given_sources(args: argparse.Namespace, names: list[str]) -> list[str | None]:
    """``--source NAME=SOURCE`` for each dataset of the command line."""
    from armlab.transfer_files import SOURCES

    given: list[str | None] = [None] * len(names)
    for text in args.source:
        name, _, source = text.rpartition("=")
        found = [i for i, n in enumerate(names) if name and name in (n, Path(n).name)]
        if source not in SOURCES or len(found) != 1:
            raise ValueError(
                f"--source {text}: write NAME=real, NAME=sim or NAME=mock, with one of the datasets"
            )
        given[found[0]] = source
    return given


def _arm_busy(args: argparse.Namespace) -> str | None:
    """Merging takes disk and processor time that a recording or a model needs."""
    status = _agent_status(args)
    if (status.get("job") or {}).get("dataset"):
        return "finish the recording first"
    return "stop the running model first" if status.get("state") == "POLICY" else None


def _merge(args: argparse.Namespace) -> int:
    import json

    from armlab import dataset_import
    from armlab.cli.send import QuietCopy
    from armlab.jobs import merge_datasets

    class Progress(QuietCopy):
        def progress(self, fraction: float | None, phase: str) -> None:
            if not args.json:
                super().progress(fraction, phase)

    names = [args.dataset, *args.others]
    root = Path(_device(args.device).datasets.write_root).expanduser().resolve()
    target, created = root / args.output, None
    try:
        given = _given_sources(args, names)
        dataset_import.check_target(root, args.output)
        if busy := _arm_busy(args):
            raise ValueError(busy)
        each = [argparse.Namespace(**{**vars(args), "dataset": name}) for name in names]
        paths = [_closed_dataset(one) for one in each]
        if None in paths:
            return 2
        paths = [path.resolve() for path in paths]
        with _lock_all(paths, target):
            if busy := _arm_busy(args):  # a recording that was just being opened
                raise ValueError(busy)
            plan = merge_datasets.plan(paths, root, args.output, given)
            if not args.json:
                _print_plan(plan, args.dry_run)
            if plan.ok and not args.dry_run:
                params = {
                    "paths": [str(path) for path in paths],
                    "write_root": str(root),
                    "name": args.output,
                    "given": given,
                }
                try:
                    merge_datasets.run(params, Progress())
                    created = str(target)
                except Exception as exc:  # noqa: BLE001 - LeRobot raises many types
                    print(f"error: {exc}", file=sys.stderr)
                    return 1
    except AgentSilent:
        print("error: the agent is not responding", file=sys.stderr)
        return 2
    except (DatasetBusy, ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except ImportError as exc:
        print(f"error: merging needs LeRobot's packages ({exc})", file=sys.stderr)
        return 2
    if args.json:
        result = {
            "ok": plan.ok,
            "comparison": plan.comparison.to_dict(),
            "problems": plan.problems,
            "source": plan.source,
            "by_source": {s or "not_recorded": n for s, n in plan.by_source.items()},
            "bytes": plan.bytes,
            "target": str(target),
            "created": created,
        }
        print(json.dumps(result))
    elif created:
        print(f"Created {created}")
    return 0 if plan.ok else 1


def _print_plan(plan, dry_run: bool) -> None:
    _print_comparison(plan.comparison)
    if plan.problems:
        print("\nThey are not merged:")
    for problem in plan.problems:
        print(f"  {problem['message']}")
        if problem["code"] == "source_needed":
            print("  For example: " + " ".join(f"--source {d}=real" for d in problem["datasets"]))
    if plan.ok:
        if summary := plan.summary():
            print(f"\n{summary}")
        verb = "Would create" if dry_run else "Creating"
        print(f"{verb} {plan.target} ({plan.bytes / 1e6:.0f} MB).")


def _repair(args: argparse.Namespace) -> int:
    from armlab.datasets_tools import repair, validate

    path = _closed_dataset(args)
    if path is None:
        return 2
    try:
        with lock_dataset(path):
            if _recording_in_lock(args, path):
                return 2
            report = repair(path, dry_run=args.dry_run)
            if not args.dry_run and report.status == "repaired":
                try:
                    validate(path)
                except Exception as exc:  # noqa: BLE001 - repair already succeeded
                    report.notes.append(
                        f"Validation could not finish ({type(exc).__name__}); "
                        "run armlab dataset validate."
                    )
    except DatasetBusy as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2  # "busy" is not "problems found" (1): scripts must tell them apart
    except ImportError as exc:
        print(f"error: repairing needs LeRobot's packages ({exc})", file=sys.stderr)
        return 2
    verb = "would be" if args.dry_run else "were"
    text = {
        "ok": f"Nothing to repair: {report.kept} complete episode(s).",
        "repaired": f"{'Can be repaired' if args.dry_run else 'Repaired'}: "
        f"{report.kept} episode(s) kept, {report.lost} lost.",
        "empty": "No complete episode could be recovered. Nothing was changed.",
        "manual": "This dataset needs a manual look. Nothing was changed.",
    }[report.status]
    print(f"{path}\n{text}")
    if report.moved:
        print(f"{len(report.moved)} unused item(s) {verb} moved to .repair-trash/:")
        for name in report.moved:
            print(f"  {name}")
    for note in report.notes:
        print(f"note: {note}")
    return 0 if report.usable else 1


def _delete(args: argparse.Namespace) -> int:
    from armlab import recording

    root = Path(_device(args.device).datasets.write_root).expanduser()
    target = (root / args.dataset).resolve()
    try:
        # Held while it moves: a recording the agent is just opening takes the same name.
        with lock_dataset(target):
            if _recording_in_lock(args, target):
                return 2
            try:
                moved = recording.trash_dataset(root, args.dataset)
            except (ValueError, FileNotFoundError):
                print(f"error: no dataset named {args.dataset!r} in {root}", file=sys.stderr)
                return 2
    except DatasetBusy:
        print("error: a job is working on this dataset (see `armlab jobs list`)", file=sys.stderr)
        return 2
    print(f"Moved to {moved}\nUndo: armlab dataset restore {moved.name}")
    return 0


def _restore(args: argparse.Namespace) -> int:
    from armlab import recording

    root = _device(args.device).datasets.write_root
    if not args.dataset:
        entries = recording.trashed(root)
        print("\n".join(entries) if entries else "The trash is empty.")
        return 0
    try:
        path = recording.restore_dataset(root, args.dataset)
    except FileNotFoundError:
        print(f"error: {args.dataset!r} is not in the trash", file=sys.stderr)
        return 2
    except FileExistsError as exc:
        print(f"error: a dataset named {exc} exists already", file=sys.stderr)
        return 2
    print(f"Restored {path}")
    return 0


def _empty_trash(args: argparse.Namespace) -> int:
    from armlab import recording

    root = _device(args.device).datasets.write_root
    entries = recording.trashed(root)
    if not entries:
        print("The trash is empty.")
        return 0
    print("\n".join(entries))
    if not args.yes:
        try:
            answer = input(f"Delete these {len(entries)} dataset(s) for good? [y/N] ")
        except EOFError:
            answer = ""
        if answer.strip().lower() not in ("y", "yes"):
            print("Nothing deleted.")
            return 1
    print(f"Deleted {recording.empty_trash(root, entries)} dataset(s).")
    return 0


def _import_dataset(args: argparse.Namespace) -> int:
    import uuid

    from armlab import dataset_import as imports
    from armlab.cli import daemon
    from armlab.cli.send import QuietCopy
    from armlab.jobs.import_hub import parse

    class Console(QuietCopy):
        record = {"id": uuid.uuid4().hex[:12]}

        def begin_commit(self):
            pass

    cfg = _device(args.device).datasets
    root = Path(cfg.write_root).expanduser().resolve()
    try:
        if args.hub:
            source = parse(args.hub, args.revision)
        else:
            if args.revision:
                raise ValueError("--revision requires --hub")
            source = imports.Source("folder", Path(args.folder).expanduser().resolve())
        plan = imports.inspect(source, root, read_roots=cfg.read_roots)
        name = args.name if args.name is not None else plan["name"]
        imports.check_target(root, name)
        print(f"{name}: {plan['episodes']} episodes, {plan['frames']} frames, {plan['fps']} fps")
        print(f"{plan['files']} files, {plan['bytes']} bytes, {plan['skipped']} skipped")
        if plan["revision"]:
            print(
                f"{source.repo_id} at {plan['revision']} (license: {plan['license'] or 'unknown'})"
            )
        for key in ("robot_type", "cameras", "tasks", "free_bytes"):
            if plan[key]:
                print(f"{key}: {plan[key]}")
        for warning in plan["warnings"]:
            print(warning)
        for problem in plan["training_problems"]:
            print(f"Cannot be trained here: {problem}")
        if plan["problems"]:
            raise ValueError(plan["problems"][0])
        if not args.yes and input("Add dataset? [y/N] ").strip().lower() not in ("y", "yes"):
            return 0
        params = dict(name=name, write_root=str(root), approval=plan["approval"])
        with lock_dataset(root / name):
            if daemon._read_pid() and _recording_path(args) is not None:
                raise ValueError("Finish the recording first.")
            if args.hub:
                params.update(repo_id=source.repo_id, revision=plan["revision"])
                imports.run_hub(params, Console())
            else:
                params.update(path=str(source.path))
                imports.run_folder(params, Console(), read_roots=cfg.read_roots)
        print(f"Added {name}")
        return 0
    except AgentSilent:
        print("error: the agent is not responding", file=sys.stderr)
    except (ValueError, RuntimeError, ImportError, DatasetBusy, OSError, EOFError) as exc:
        print(f"error: {exc}", file=sys.stderr)
    return 2


def run(args: argparse.Namespace) -> int:
    from armlab import paths

    actions = {
        "import": _import_dataset,
        "list": _list,
        "revision": _revision,
        "validate": _validate,
        "compare": _compare,
        "merge": _merge,
        "repair": _repair,
        "delete": _delete,
        "restore": _restore,
        "empty-trash": _empty_trash,
    }
    try:
        return actions[args.action](args)
    except paths.DeviceNotFound as exc:  # no device, or a device file that cannot be used
        print(f"error: {exc}", file=sys.stderr)  # the same as every other command
        return 2
