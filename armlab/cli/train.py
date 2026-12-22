"""``armlab train``: train a policy on Hugging Face Jobs (the same flow as the panel)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from armlab.cli.dataset import _closed_dataset


def add_arguments(p: argparse.ArgumentParser) -> None:
    from armlab.trainruns import Options

    default = Options()
    sub = p.add_subparsers(dest="action", metavar="<action>", required=True)
    sub.add_parser("hardware", help="GPUs of Hugging Face Jobs and their price now")
    for name, text in (
        ("plan", "show what a training would use and cost at most; starts nothing"),
        ("start", "show the same, ask, and start the paid training"),
    ):
        s = sub.add_parser(name, help=text)
        s.add_argument("dataset", help="an uploaded dataset: name or path")
        s.add_argument("--steps", type=int, default=default.steps)
        s.add_argument("--batch-size", type=int, default=default.batch_size)
        s.add_argument("--gpu", default=default.flavor, help="a name of `armlab train hardware`")
        s.add_argument(
            "--minutes",
            type=int,
            default=default.minutes,
            help="time limit; the training is stopped there (default: %(default)s)",
        )
        s.add_argument("--device", default=None, help="device name or YAML path")
    sub.add_parser("list", help="trainings started from this computer")
    s = sub.add_parser("status", help="ask Hugging Face how a training is doing")
    s.add_argument("id")
    s = sub.add_parser("logs", help="the last output of a training")
    s.add_argument("id")
    s.add_argument("-n", "--lines", type=int, default=50)
    s = sub.add_parser("cancel", help="stop a training")
    s.add_argument("id")


def run(args: argparse.Namespace) -> int:
    from armlab.hfjobs import JobsError
    from armlab.jobs.manager import Refused

    try:
        return globals()[f"_{args.action}"](args)
    except KeyError:
        print(f"error: no training {getattr(args, 'id', '')!r}", file=sys.stderr)
        return 2
    except (JobsError, Refused, RuntimeError, OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


def _hardware(args: argparse.Namespace) -> int:
    from armlab import hfjobs

    for f in sorted(hfjobs.hardware(), key=lambda f: f.usd_per_minute):
        note = "" if f.available else "  (busy now)"
        print(f"{f.name:<18} {f.title:<28} {f.vram:>7}  ${f.usd_per_minute * 60:.2f}/hour{note}")
    return 0


def _plan(args: argparse.Namespace) -> int:
    return 2 if _show(args) is None else 0


def _show(args: argparse.Namespace) -> tuple[Path, dict[str, Any], str] | None:
    from armlab import trainruns

    path = _closed_dataset(args)
    if path is None:
        return None
    options = {
        "steps": args.steps,
        "batch_size": args.batch_size,
        "flavor": args.gpu,
        "minutes": args.minutes,
    }
    plan = trainruns.preview(path, options)
    print(f"Account   {plan['account']} (Hugging Face)")
    print(f"Data      {plan['dataset']} at {plan['revision']}")
    print(f"          {plan['episodes']} episodes, {plan['frames']} frames")
    if plan["local_changes"]:
        print("          The local copy changed since: the uploaded version is trained.")
    print(f"Training  ACT, {plan['steps']} steps, batch size {plan['batch_size']}")
    for run_id in plan["maybe_running"]:
        print(f"          Training {run_id} got no answer and is not listed by Hugging Face.")
        print("          If it was started after all, both cost money.")
    print(f"Model     {plan['output']} (new private repository)")
    print(f"Machine   {plan['hardware']}, ${plan['usd_per_minute']} per minute")
    print(f"Cost      at most ${plan['max_usd']}: stopped after {plan['minutes']} minutes")
    print("          Storage on Hugging Face is not included.")
    return path, options, plan["approval"]


def _start(args: argparse.Namespace) -> int:
    from armlab import trainruns
    from armlab.training import ACTIVE

    if not (sys.stdin.isatty() and sys.stdout.isatty()):  # the cost must be seen
        print("error: starting costs money and needs a yes in a terminal", file=sys.stderr)
        return 2
    shown = _show(args)
    if shown is None:
        return 2
    print("\nThe Hugging Face login of this computer is given to the training machine.")
    try:
        answer = input("Start this paid training? Type yes: ")
    except (EOFError, KeyboardInterrupt):
        answer = ""
    if answer.strip().lower() != "yes":
        print("Not started.")
        return 1
    run = trainruns.start(*shown)
    if run["state"] == "submission_unknown":
        print(
            "Hugging Face did not answer: the training may be running. Do not start it again; "
            f"check it with `armlab train status {run['id']}` or at {trainruns.JOBS_PAGE}",
            file=sys.stderr,
        )
        return 1
    code = _describe(run)
    if run["state"] in ACTIVE:
        print(f"It goes on when this computer is off. Follow it: `armlab train status {run['id']}`")
    return code


def _list(args: argparse.Namespace) -> int:
    from armlab.training import RunStore

    store = RunStore()
    runs = store.list()
    for name in store.unreadable():
        print(f"warning: {store.folder / name} cannot be read", file=sys.stderr)
    if not runs:
        print("No trainings yet.")
    for r in runs[:20]:
        print(
            f"{r['id']}  {r['state']:<18}  {r['dataset']}  up to ${r['max_usd']}  "
            f"checked {r['checked_at'] or 'never'}"
        )
    return 0


def _time(seconds: float) -> str:
    minutes = round(seconds / 60)
    if minutes < 1:
        return "less than a minute"
    return f"{minutes // 60} h {minutes % 60} min" if minutes >= 60 else f"{minutes} min"


def _describe(run: dict[str, Any]) -> int:
    from armlab import trainruns

    shown = trainruns.public(run)
    step = f"  step {run['step']}/{run['spec']['steps']}" if run["step"] else ""
    print(f"{run['id']}  {run['state']}{step}")
    if run["message"]:
        print(run["message"])
    if shown["loss_broken"]:
        print(f"Loss: not a number at step {run['loss_step']}. The training has gone wrong.")
    elif run["loss_step"] is not None:
        print(f"Loss: {run['loss']:g} at step {run['loss_step']}")
    if shown["elapsed_s"] is not None:
        cost = f", about ${shown['cost']}" if shown["cost"] else ""
        left = shown["left_s"]
        left = "" if left is None else f"; about {_time(left)} left (estimate)"
        over = "" if shown["left_s"] is None and run["ended_unix"] else " so far"
        print(f"Time: {_time(shown['elapsed_s'])}{over}{cost}{left}")
    if shown["late"]:
        print(f"At this speed it will not finish within its {run['minutes']} minutes.")
    if run["check_error"]:
        print(f"Could not check now: {run['check_error']}")
    print(f"Last confirmed: {run['checked_at'] or 'never'}")
    if run["url"]:
        print(f"Job: {run['url']}")
    output = run["spec"]["output"]
    if run["output_state"] == "verified":
        print(f"Model: {output} at {run['output_revision']}")
    elif run["output_state"] == "missing":
        print(f"No finished model in {output}; it may hold checkpoints.")
    failed = run["state"] == "failed" or (
        run["state"] == "done" and run["output_state"] == "missing"
    )
    return 1 if failed else 0


def _status(args: argparse.Namespace) -> int:
    from armlab import trainruns

    return _describe(trainruns.refresh(args.id))


def _logs(args: argparse.Namespace) -> int:
    from armlab import trainruns

    print(trainruns.log_tail(args.id, args.lines))
    return 0


def _cancel(args: argparse.Namespace) -> int:
    from armlab import trainruns

    _describe(trainruns.cancel(args.id))
    return 0
