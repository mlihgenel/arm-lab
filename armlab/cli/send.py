"""``armlab send``: copy a recorded dataset elsewhere, in the foreground (no agent needed)."""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

from armlab.cli.dataset import _closed_dataset
from armlab.jobs import DatasetBusy, lock_dataset


def add_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("dataset", help="dataset name (in the device's dataset folder) or path")
    where = p.add_mutually_exclusive_group(required=True)
    where.add_argument("--hub", action="store_true", help="upload to the Hugging Face Hub")
    where.add_argument("--to", metavar="TARGET", help="copy over SSH to a target of targets.yaml")
    p.add_argument("--repo-id", help="default: <your user>/<dataset name>")
    p.add_argument("--public", action="store_true", help="visible to everyone (default: private)")
    p.add_argument("--license", help="with --hub: the license of the dataset card")
    p.add_argument("--device", default=None, help="device name or YAML path")


class Console:
    """The job context of a foreground run."""

    def progress(self, fraction: float | None, phase: str) -> None:
        print(f"-- {phase}", flush=True)

    def log(self, line: str) -> None:
        print(line, flush=True)

    def run(self, command: list[str]) -> int:
        return subprocess.call(command)

    def child(self, command: list[str], **kwargs):
        return subprocess.Popen(command, **kwargs)


class QuietCopy(Console):
    """Progress lines only when the phase changes (a copy reports every file)."""

    last = ""

    def progress(self, fraction: float | None, phase: str) -> None:
        if phase != self.last:
            self.last = phase
            super().progress(fraction, phase)


def run(args: argparse.Namespace) -> int:
    path = _closed_dataset(args)
    if path is None:
        return 2
    try:
        with lock_dataset(path):
            return _send(args, path)
    except DatasetBusy as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


def _send(args: argparse.Namespace, path: Path) -> int:
    from armlab import hub

    if args.to:
        from armlab import targets

        try:
            result = targets.send(path, args.to, QuietCopy())
        except Exception as exc:  # noqa: BLE001
            print(f"error: {exc}", file=sys.stderr)
            return 1
        print(f"Done: {result['where']} ({result['files']} files)")
        return 0
    repo_id = args.repo_id
    if not repo_id:
        who = hub.identity()
        if not who["user"]:
            print(f"error: {who['reason']}", file=sys.stderr)
            return 2
        repo_id = f"{who['user']}/{path.name}"
    params = {
        "path": str(path),
        "repo_id": repo_id,
        "private": not args.public,
    }
    if args.license is not None:
        params["license"] = args.license
    try:
        if args.public and hub.added_licenses(hub.read_sidecar(path)):
            print("Share it only if its owner allows it.")
        result = hub.run(params, Console())
    except ImportError as exc:
        print(f"error: uploading needs LeRobot's packages ({exc})", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"Done: {result['url']} ({result['revision']}, verified={result['verified']})")
    return 0
