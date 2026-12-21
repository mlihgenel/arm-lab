"""``armlab setup --web``: start the shared agent in setup mode.

Saving the profile activates the run worker in the same panel session. The process retains
its terminal lifetime, including the SSH tunnel for ``armlab connect --setup``.
"""

from __future__ import annotations

import argparse
import logging
import sys

from armlab.config import DEFAULT_PORT

log = logging.getLogger("armlab.setup")
HOST = "127.0.0.1"


def exit_when_closed(stream, request_exit) -> None:
    """Run ``request_exit`` once ``stream`` ends or fails: the terminal this server lives in is
    gone (an SSH connection dropped, a tunnel was closed). Typed input is read and ignored."""
    try:
        while stream.read(1024):
            pass
    except (OSError, ValueError):
        pass
    request_exit()


def serve(args: argparse.Namespace) -> int:
    from armlab import paths
    from armlab.agent.__main__ import serve_runtime
    from armlab.agent.runtime import AgentRuntime
    from armlab.cli.daemon import status_json
    from armlab.config import load_safety
    from armlab.gcutil import install_gc_monitor
    from armlab.setupmode import MockBench, Wizard

    port = args.port or DEFAULT_PORT
    if status_json(port) is not None:
        print(
            f"error: an agent is already running on port {port}. Stop it with `armlab stop`, "
            "or choose another port with --port.",
            file=sys.stderr,
        )
        return 1
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    wizard = MockBench().wizard(persist_mock=True) if args.mock else Wizard()
    try:
        safety = load_safety(paths.user_safety_file())
    except (OSError, ValueError) as exc:
        print(f"error: cannot start setup: {exc}", file=sys.stderr)
        return 2
    runtime = AgentRuntime(wizard=wizard, safety=safety)
    install_gc_monitor()  # the run mode that follows Save logs long pauses too
    print(f"arm-lab setup (no arm is touched){' [mock ports and cameras]' if args.mock else ''}")
    return serve_runtime(
        runtime,
        host=HOST,
        port=port,
        open_browser=False if args.no_open else None,
        exit_on_stdin=getattr(args, "exit_when_closed", False),
        announce_setup=True,
    )
