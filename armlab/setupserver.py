"""``armlab setup --web``: serve the setup wizard instead of a robot agent.

Same panel, same pairing and one-operator rules as ``python -m armlab.agent``, but there is no
arm, no control thread and no job queue. It ends when the user presses Ctrl-C or finishes.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys

from armlab import oscompat
from armlab.cli import panel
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
    import uvicorn

    from armlab.agent.__main__ import _agent_server, _want_browser
    from armlab.cli.daemon import status_json
    from armlab.setupmode import MockBench, SetupWorker, Wizard
    from armlab.web.app import create_app
    from armlab.web.sessions import PanelSessions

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
    wizard = MockBench().wizard() if args.mock else Wizard()
    sessions = PanelSessions()
    app = create_app(SetupWorker(wizard), sessions=sessions, setup=wizard)
    credential = panel.key_file(port)
    written = False

    def on_started() -> None:
        import threading

        nonlocal written
        oscompat.atomic_write_text(credential, json.dumps({"host": HOST, "key": sessions.key}))
        written = True
        if _want_browser(False if args.no_open else None):
            threading.Thread(
                target=panel.run,
                args=(argparse.Namespace(port=port, local_port=None, url=False),),
                name="armlab-browser",
                daemon=True,
            ).start()
        else:
            print(f"Setup is running. Open it with: armlab panel --port {port}")

    server = _agent_server(
        uvicorn.Config(
            app,
            host=HOST,
            port=port,
            log_level="warning",
            proxy_headers=False,
            access_log=False,
            timeout_graceful_shutdown=2,
        ),
        on_started,
    )
    app.state.request_exit = lambda: setattr(server, "should_exit", True)
    if getattr(args, "exit_when_closed", False):
        # `armlab connect HOST --setup` runs this over SSH. A closed tunnel must not leave a setup
        # page behind holding the agent's port.
        import threading

        threading.Thread(
            target=exit_when_closed,
            args=(sys.stdin, app.state.request_exit),
            name="armlab-hangup",
            daemon=True,
        ).start()
    print(f"arm-lab setup (no arm is touched){' [mock ports and cameras]' if args.mock else ''}")
    try:
        server.run()
    finally:
        if written:
            try:
                if json.loads(credential.read_text(encoding="utf-8")).get("key") == sessions.key:
                    credential.unlink()
            except (OSError, ValueError):
                log.warning("could not remove the local panel credential")
        sessions.clear()
        wizard.emergency("The setup page stopped")  # a running calibration closes its port
    return 0
