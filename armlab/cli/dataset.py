"""``armlab dataset``: list, check and repair recorded datasets."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path


def add_arguments(p: argparse.ArgumentParser) -> None:
    sub = p.add_subparsers(dest="action", metavar="<action>", required=True)
    s = sub.add_parser("list", help="show the datasets of a device")
    s.add_argument("--device", default=None, help="device name or YAML path")
    s = sub.add_parser("validate", help="check that a dataset is complete and consistent")
    s.add_argument("dataset", help="dataset name (in the device's dataset folder) or path")
    s.add_argument("--device", default=None, help="device name or YAML path")
    s = sub.add_parser("repair", help="make a dataset loadable after a crash or power cut")
    s.add_argument("dataset", help="dataset name (in the device's dataset folder) or path")
    s.add_argument("--dry-run", action="store_true", help="only report what would change")
    s.add_argument("--device", default=None, help="device name or YAML path")


def _device(name: str | None):
    from armlab import paths
    from armlab.config import load_device

    return load_device(paths.resolve_device(name).path)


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
        print(
            f"{r['name']:<{width}}  {r['episodes']:>4} episodes  {r['frames']:>7} frames  {status}"
        )
    return 0


def _recording_path(args: argparse.Namespace) -> Path | None:
    """The dataset a running agent is recording right now, if any."""
    from armlab import paths
    from armlab.cli import daemon

    try:
        cfg = _device(args.device)
    except (paths.DeviceNotFound, ValueError):
        return None
    info = daemon._read_pid()
    snap = daemon.status_json(int(info["port"]) if info else cfg.server.port, timeout=1.0) or {}
    name = (snap.get("job") or {}).get("dataset")
    return (Path(cfg.datasets.write_root).expanduser() / name).resolve() if name else None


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
    if _recording_path(args) == path.resolve():
        print("error: the agent is recording this dataset; stop it first", file=sys.stderr)
        return None
    return path


def _validate(args: argparse.Namespace) -> int:
    from armlab.datasets_tools import validate

    path = _closed_dataset(args)
    if path is None:
        return 2
    try:
        report = validate(path)
    except ImportError as exc:
        print(f"error: checking needs LeRobot's packages ({exc})", file=sys.stderr)
        return 2
    print(f"{path}\n{report.episodes} episode(s): {'OK' if report.ok else 'problems found'}")
    for problem in report.problems:
        print(f"  {problem}")
    return 0 if report.ok else 1


def _repair(args: argparse.Namespace) -> int:
    from armlab.datasets_tools import repair

    path = _closed_dataset(args)
    if path is None:
        return 2
    try:
        report = repair(path, dry_run=args.dry_run)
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


def run(args: argparse.Namespace) -> int:
    return {"list": _list, "validate": _validate, "repair": _repair}[args.action](args)
