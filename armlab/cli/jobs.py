"""``armlab jobs``: the background tasks of this computer (they run with or without the agent)."""

from __future__ import annotations

import argparse
import sys

from armlab.jobs import Store


def add_arguments(p: argparse.ArgumentParser) -> None:
    sub = p.add_subparsers(dest="action", metavar="<action>", required=True)
    sub.add_parser("list", help="recent jobs")
    s = sub.add_parser("logs", help="the output of a job")
    s.add_argument("id", help="the id of armlab jobs list")
    s.add_argument("-n", "--lines", type=int, default=50, help="last lines to show (default: 50)")
    s = sub.add_parser("cancel", help="stop a job")
    s.add_argument("id", help="the id of armlab jobs list")


def run(args: argparse.Namespace) -> int:
    store = Store()
    if args.action == "list":
        records = store.list()
        if not records:
            print("No jobs.")
        for r in records[:20]:
            note = r["message"] if r["state"] in ("failed", "lost") else r["phase"]
            print(
                f"{r['id']}  {r['state']:<9}  {r['kind']:<15}  {r['dataset'] or '-'}"
                + (f"  {note}" if note and r["state"] != "done" else "")
            )
        return 0
    try:
        store.get(args.id)
    except KeyError:
        print(f"error: no job {args.id!r}", file=sys.stderr)
        return 2
    if args.action == "logs":
        print(store.log_tail(args.id, args.lines))
        return 0
    record = store.request_cancel(args.id)
    if record is None:
        record = store.get(args.id)
        print(f"error: the job is {record['state']}", file=sys.stderr)
        return 1
    print("Cancelled." if record["state"] == "cancelled" else "Cancel requested.")
    return 0
