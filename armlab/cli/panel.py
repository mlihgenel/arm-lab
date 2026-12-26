"""Open the running agent's panel using an expiring, single-use link."""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

from armlab import paths
from armlab.config import port_number
from armlab.web.sessions import PANEL_HEADER, PANEL_PROTOCOL

NO_BROWSER = 3  # exit code: the agent answers, but this computer has no browser to open


def key_file(port: int) -> Path:
    return paths.state_dir() / f"panel-{port}.key"


def local_opener():
    # Explicitly bypass proxy settings and redirects for loopback credentials.
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None

    return urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())


def _credential(port: int) -> tuple[str, str]:
    if not 1 <= port <= 65535:
        raise ValueError("invalid agent port")
    credential = json.loads(key_file(port).read_text(encoding="utf-8"))
    host, key = credential["host"], credential["key"]
    if host not in ("127.0.0.1", "localhost", "[::1]"):
        raise ValueError("invalid agent address")
    if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", key):
        raise ValueError("invalid local panel key")
    return host, key


def local_request(port: int, path: str, *, body: dict | None = None, timeout: float = 2):
    host, key = _credential(port)
    request = urllib.request.Request(
        f"http://{host}:{port}{path}",
        data=None if body is None else json.dumps(body).encode(),
        headers={PANEL_HEADER: key, "Content-Type": "application/json"},
    )
    with local_opener().open(request, timeout=timeout) as response:
        return json.load(response)


def panel_url(port: int, local_port: int | None = None) -> str:
    host = "127.0.0.1" if local_port is not None else _credential(port)[0]
    if local_port is not None and not 1 <= local_port <= 65535:
        raise ValueError("invalid forwarded port")
    visible = f"{host}:{local_port or port}"
    reply = local_request(port, "/api/pairing", body={"host": visible})
    ticket = reply.get("ticket")
    if (
        reply.get("panel_protocol") != PANEL_PROTOCOL
        or not isinstance(ticket, str)
        or not re.fullmatch(r"[A-Za-z0-9_-]{43}", ticket)
    ):
        raise ValueError("incompatible agent panel protocol")
    return f"http://{visible}/#pair={ticket}"


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--port", type=port_number, help="agent port")
    parser.add_argument("--local-port", type=port_number, help="browser port for an SSH tunnel")
    parser.add_argument(
        "--url", action="store_true", help="print a one-time link instead of opening it"
    )


def run(args: argparse.Namespace) -> int:
    from armlab.cli.daemon import _read_pid, _resolve

    try:
        running = _read_pid() if args.port is None else None
        if args.port is not None:
            port = args.port
        elif running is not None:
            port = int(running["port"])
        else:
            _, port = _resolve(argparse.Namespace(device=None, port=None))
        url = panel_url(port, args.local_port)
    except (OSError, ValueError, KeyError, TypeError, paths.DeviceNotFound) as exc:
        detail = exc.reason if isinstance(exc, urllib.error.URLError) else type(exc).__name__
        print(
            f"error: cannot open the panel ({detail}); check the agent port and version",
            file=sys.stderr,
        )
        return 1
    if args.url:
        print(url)
    else:
        import webbrowser

        if not webbrowser.open(url):
            print(
                "Could not open a browser. Run armlab panel --url for a fresh link.",
                file=sys.stderr,
            )
            return NO_BROWSER
    return 0
