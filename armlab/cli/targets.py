"""``armlab targets``: the computers datasets can be sent to (``targets.yaml``)."""

from __future__ import annotations

import argparse
import sys


def add_arguments(p: argparse.ArgumentParser) -> None:
    sub = p.add_subparsers(dest="action", metavar="<action>", required=True)
    sub.add_parser("list", help="the configured targets")
    s = sub.add_parser("check", help="test the SSH login and what is installed there")
    s.add_argument("name", help="a name of targets.yaml")


def run(args: argparse.Namespace) -> int:
    from armlab import targets

    try:
        if args.action == "list":
            known = targets.load_targets()
            if not known:
                print(f"No targets. Describe them in {targets.targets_file()} (docs/remote.md).")
            for name, t in known.items():
                print(f"{name:16} {t.ssh}:{t.datasets_dir}")
            return 0
        results = targets.check(targets.target(args.name))
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    for what, ok, detail in results:
        print(f"{'ok  ' if ok else 'FAIL'} {what}: {detail}")
    # LeRobot and a GPU matter only for training; the transfer needs the first two
    return 0 if len(results) >= 2 and all(ok for _, ok, _ in results[:2]) else 1
