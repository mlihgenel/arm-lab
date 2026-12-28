"""The ``armlab`` command (docs/usage.md, docs/remote.md).

Subcommands are small and do one thing, in the spirit of LeRobot's ``lerobot-*`` tools:

    armlab setup             create a device file (find ports, cameras, calibration ids)
    armlab doctor            check this computer and a device file, with a fix for each problem
    armlab devices           list device files
    armlab serve             run the agent in the foreground (opens the panel)
    armlab start|stop|restart|status|logs   run the agent in the background
    armlab dataset list|import|validate|compare|merge|repair|delete|restore|empty-trash
                             recorded datasets; check, merge, repair after a crash, trash
    armlab jobs list|logs|cancel            background tasks
    armlab sim generate      make simulated episodes without a person
    armlab send NAME --hub|--to TARGET      upload or copy a dataset
    armlab train hardware|plan|start|list|status|logs|cancel
                             train on Hugging Face Jobs (paid)
    armlab targets list|check               computers to copy to over SSH
    armlab assistant setup|status           the assistant in the panel (paid, with your own key)
    armlab panel             print or open a one-time link to the running panel
    armlab open              choose: this computer, a remote device or the demo
    armlab connect HOST      from another computer: start the agent over SSH and tunnel to it
    armlab service install|uninstall|show   optional: start the agent at boot (systemd, Linux)
    armlab benchmark         read-only control-loop timing report (mock by default)

Heavy modules are imported inside each command, so ``armlab --help`` stays instant.
"""

from __future__ import annotations

import argparse
import sys

from armlab import __version__


def _parser() -> argparse.ArgumentParser:
    from armlab.agent.__main__ import add_serve_arguments

    p = argparse.ArgumentParser(
        prog="armlab",
        description="Web panel and agent for LeRobot SO-101 arms.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Run `armlab <command> --help` for the options of a command.",
    )
    p.add_argument("--version", action="version", version=f"armlab {__version__}")
    sub = p.add_subparsers(dest="command", metavar="<command>", required=True)

    s = sub.add_parser("serve", help="run the agent in the foreground")
    add_serve_arguments(s)
    s.add_argument(
        "--open",
        dest="open_browser",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="open the panel in a browser (default: when a local display is available)",
    )

    s = sub.add_parser("setup", help="create a device file for your arms and camera")
    from armlab.cli import setup as setup_cmd

    setup_cmd.add_arguments(s)

    s = sub.add_parser("doctor", help="check the installation and a device file")
    s.add_argument("--device", default=None, help="device name or YAML path")
    s.add_argument("--json", action="store_true", help="print the checks as JSON")
    s.add_argument("--sim", action="store_true", help="check a simulated follower profile")

    sub.add_parser("devices", help="list device files")

    from armlab.cli import daemon

    for name, text in (
        ("start", "start the agent in the background"),
        ("restart", "restart the background agent"),
    ):
        s = sub.add_parser(name, help=text)
        daemon.add_start_arguments(s)
    s = sub.add_parser("stop", help="stop the background agent (it parks the arm first)")
    s.add_argument(
        "--timeout",
        type=float,
        default=daemon.STOP_TIMEOUT_S,
        help="seconds to wait for a clean exit before killing the agent",
    )
    s = sub.add_parser("status", help="show whether the background agent runs")
    s.add_argument("--json", action="store_true", help="machine-readable launch status")
    s.add_argument("--device", help="with --json: check the requested profile")
    s.add_argument("--sim", action="store_true", help="with --json: compare simulation mode")
    from armlab.config import port_number

    s.add_argument("--port", type=port_number, help="with --json: probe this port")
    from armlab.cli import panel

    panel.add_arguments(
        sub.add_parser("panel", help="open a paired browser tab for the running agent")
    )
    s = sub.add_parser("logs", help="show the agent log")
    s.add_argument("-n", "--lines", type=int, default=50)
    s.add_argument("-f", "--follow", action="store_true")

    s = sub.add_parser("dataset", help="list, check or repair recorded datasets")
    from armlab.cli import dataset

    dataset.add_arguments(s)

    s = sub.add_parser("jobs", help="background tasks: list, logs, cancel")
    from armlab.cli import jobs

    jobs.add_arguments(s)

    s = sub.add_parser("sim", help="make simulated episodes without a person")
    from armlab.cli import sim

    sim.add_arguments(s)

    s = sub.add_parser("send", help="upload a dataset to Hugging Face or copy it over SSH")
    from armlab.cli import send

    send.add_arguments(s)

    s = sub.add_parser("train", help="train a policy on Hugging Face Jobs (paid)")
    from armlab.cli import train

    train.add_arguments(s)

    s = sub.add_parser("targets", help="computers datasets can be sent to over SSH")
    from armlab.cli import targets

    targets.add_arguments(s)

    s = sub.add_parser("assistant", help="install the assistant of the panel (paid)")
    from armlab.cli import assistant

    assistant.add_arguments(s)

    s = sub.add_parser("open", help="choose this computer, a remote device or the demo")
    from armlab.cli import launcher

    launcher.add_arguments(s)

    s = sub.add_parser("connect", help="start the agent on another computer and open a tunnel")
    from armlab.cli import remote

    remote.add_arguments(s)
    s.add_argument("--sim", action="store_true", help=argparse.SUPPRESS)

    s = sub.add_parser("service", help="optional: start the agent at boot (systemd, Linux)")
    from armlab.cli import service

    service.add_arguments(s)
    s.add_argument("--sim", action="store_true", help=argparse.SUPPRESS)

    s = sub.add_parser("benchmark", help="measure control-loop timing read-only (mock by default)")
    from armlab.cli import benchmark

    benchmark.add_arguments(s)
    return p


OLD_PYTHON = """\
error: this version of arm-lab needs Python 3.12 or 3.13, and this environment has {}.{}.

In the arm-lab folder, one of these:
  make arms               an environment of its own for arm-lab, with a Python that fits
                          (Windows: .\\start.cmd arms)
  git checkout v0.2.0     the last version for Python 3.10, 3.11 and LeRobot 0.4\
"""


def main(argv: list[str] | None = None) -> int:
    # pip looks at the Python only when it installs: after a `git pull` nothing else would say this.
    if sys.version_info < (3, 12):  # noqa: UP036
        print(OLD_PYTHON.format(*sys.version_info[:2]), file=sys.stderr)
        return 1
    p = _parser()
    args = p.parse_args(argv)
    cmd = args.command
    if cmd in ("connect", "service") and getattr(args, "sim", False):
        print("error: simulation selection is only supported for local agents", file=sys.stderr)
        return 2
    if cmd == "serve":
        from armlab.agent.__main__ import serve

        return serve(p, args)
    if cmd == "setup":
        from armlab.cli.setup import run

        return run(args)
    if cmd == "doctor":
        from armlab.cli.doctor import run

        return run(args)
    if cmd == "devices":
        return _devices()
    if cmd == "panel":
        from armlab.cli import panel

        return panel.run(args)
    if cmd in ("start", "stop", "restart", "status", "logs"):
        from armlab.cli import daemon

        return getattr(daemon, cmd)(args)
    if cmd == "dataset":
        from armlab.cli.dataset import run

        return run(args)
    if cmd == "jobs":
        from armlab.cli.jobs import run

        return run(args)
    if cmd == "sim":
        from armlab.cli.sim import run

        return run(args)
    if cmd == "send":
        from armlab.cli.send import run

        return run(args)
    if cmd == "train":
        from armlab.cli.train import run

        return run(args)
    if cmd == "targets":
        from armlab.cli.targets import run

        return run(args)
    if cmd == "assistant":
        from armlab.cli.assistant import run

        return run(args)
    if cmd == "open":
        from armlab.cli.launcher import run

        return run(args)
    if cmd == "connect":
        from armlab.cli.remote import run

        return run(args)
    if cmd == "service":
        from armlab.cli.service import run

        return run(args)
    if cmd == "benchmark":
        from armlab.cli.benchmark import run

        return run(args)
    p.error(f"unknown command {cmd!r}")
    return 2


def _devices() -> int:
    from armlab import paths

    entries = paths.list_devices()
    try:
        default = paths.resolve_device(None).name
    except paths.DeviceNotFound:
        default = None
    for e in entries:
        mark = "*" if e.name == default else " "
        kind = "built-in" if e.builtin else str(e.path)
        print(f"{mark} {e.name:20} {kind}")
    if default is None:
        print("\nNo default device. Create one with `armlab setup`.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
