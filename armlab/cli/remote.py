"""``armlab connect HOST``: use an agent that runs on another computer (docs/remote.md).

1. Over SSH, start the agent there (``armlab start``; nothing happens if it already runs).
2. Open an SSH tunnel ``localhost:<local-port> -> <host>:127.0.0.1:<port>``.
3. Open the panel in the browser. Ctrl-C closes the tunnel; the agent keeps running unless
   ``--stop-on-exit`` is given (stopping parks the arm, so it is never automatic).

Per-host settings can live in ``<config>/remotes.yaml``::

    my-jetson:                    # the name you pass to `armlab connect`
      ssh: user@jetson.local      # optional, default: the name itself (an ~/.ssh/config alias)
      activate: conda activate lerobot   # optional: run before armlab on the remote side
      device: so101               # optional
      port: 8000                  # optional
"""

from __future__ import annotations

import argparse
import json
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import webbrowser

import yaml

from armlab import oscompat, paths
from armlab.cli.panel import local_opener
from armlab.web.sessions import PANEL_PROTOCOL


def add_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "host", help="SSH host (an ~/.ssh/config alias, user@host, or a remotes.yaml name)"
    )
    p.add_argument(
        "--remote-env",
        default=None,
        help="shell command run before armlab on the remote side, "
        "e.g. 'source ~/venv/bin/activate' or 'conda activate lerobot'",
    )
    p.add_argument("--device", default=None, help="device on the remote computer")
    p.add_argument("--port", type=int, default=None, help="agent port on the remote (default 8000)")
    p.add_argument("--local-port", type=int, default=None, help="local port (default: --port)")
    p.add_argument("--no-start", action="store_true", help="only tunnel; do not start the agent")
    p.add_argument(
        "--stop-on-exit", action="store_true", help="stop the remote agent (parks the arm) on exit"
    )
    p.add_argument("--no-browser", action="store_true", help="do not open a browser")


def _settings(args: argparse.Namespace) -> dict:
    path = paths.config_dir() / "remotes.yaml"
    remotes = {}
    if path.is_file():
        remotes = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    s = dict(remotes.get(args.host) or {})
    return {
        "ssh": s.get("ssh", args.host),
        "activate": args.remote_env if args.remote_env is not None else s.get("activate"),
        "device": args.device or s.get("device"),
        "port": int(args.port or s.get("port") or 8000),
    }


def remote_command(activate: str | None, *words: str) -> str:
    """Shell command for ssh: optional environment activation, then armlab."""
    cmd = shlex.join(["armlab", *words])
    return f"{activate} && {cmd}" if activate else cmd


def _ssh(target: str, command: str) -> int:
    # `--` keeps a destination from ever being read as an ssh option
    return subprocess.call(
        [
            "ssh",
            "-o",
            "ConnectTimeout=10",
            "-o",
            "StrictHostKeyChecking=yes",
            "--",
            target,
            command,
        ]
    )


def _panel_link(target: str, activate: str | None, port: int, local: int) -> str | None:
    command = remote_command(
        activate, "panel", "--url", "--port", str(port), "--local-port", str(local)
    )
    result = subprocess.run(
        [
            "ssh",
            "-o",
            "ConnectTimeout=10",
            "-o",
            "StrictHostKeyChecking=yes",
            "--",
            target,
            command,
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    url = result.stdout.strip()
    if result.returncode or not re.fullmatch(
        rf"http://127\.0\.0\.1:{local}/#pair=[A-Za-z0-9_-]{{43}}", url
    ):
        return None
    return url


def _port_free(port: int) -> bool:
    return oscompat.port_free(port)


def _wait_for_tunnel(tunnel: subprocess.Popen, port: int) -> bool:
    deadline = time.monotonic() + 10
    opener = local_opener()
    while tunnel.poll() is None and time.monotonic() < deadline:
        try:
            with opener.open(f"http://127.0.0.1:{port}/api/health", timeout=0.5) as reply:
                body = json.load(reply)
                return isinstance(body, dict) and body.get("panel_protocol") == PANEL_PROTOCOL
        except (urllib.error.HTTPError, ValueError):
            return False
        except OSError:
            time.sleep(0.1)
    return False


def run(args: argparse.Namespace) -> int:
    if shutil.which("ssh") is None:
        print("error: ssh is not installed or not on PATH", file=sys.stderr)
        return 2
    cfg = _settings(args)
    target, port = cfg["ssh"], cfg["port"]
    local = args.local_port or port
    if target.startswith("-"):
        print(f"error: {target!r} is not a valid SSH host (it starts with '-')", file=sys.stderr)
        return 2
    # Checked first: starting the remote agent and then failing here would leave it running.
    if not _port_free(local):
        print(
            f"error: local port {local} is in use (an old tunnel or a local agent?); "
            "pass --local-port",
            file=sys.stderr,
        )
        return 1

    if not args.no_start:
        words = ["start", "--port", str(port)]
        if cfg["device"]:
            words += ["--device", cfg["device"]]
        print(f"Starting the agent on {target} ...", flush=True)
        try:
            code = _ssh(target, remote_command(cfg["activate"], *words))
        except KeyboardInterrupt:
            print("\nInterrupted while starting the agent; it may still be starting on the remote.")
            return 130
        if code == 127:
            print(
                "error: `armlab` was not found on the remote computer. Install it there, or "
                "pass --remote-env with the command that activates its environment "
                "(e.g. --remote-env 'conda activate lerobot').",
                file=sys.stderr,
            )
            return code
        if code != 0:
            print(f"error: starting the remote agent failed (exit {code})", file=sys.stderr)
            return code

    tunnel = subprocess.Popen(
        [
            "ssh",
            "-N",
            "-o",
            "ExitOnForwardFailure=yes",
            "-o",
            "ServerAliveInterval=15",
            "-o",
            "StrictHostKeyChecking=yes",
            "-L",
            f"127.0.0.1:{local}:127.0.0.1:{port}",
            "--",
            target,
        ]
    )
    try:
        url = (
            _panel_link(target, cfg["activate"], port, local)
            if _wait_for_tunnel(tunnel, local)
            else None
        )
        if url is None or tunnel.poll() is not None:
            print(
                "error: could not pair with the remote agent; check the SSH host, "
                "agent port and matching arm-lab versions",
                file=sys.stderr,
            )
            return 1
        print(f"Panel: {url.partition('#')[0]}  (Ctrl-C closes the tunnel)", flush=True)
        if args.no_browser:
            print(f"One-time link (expires in 90 seconds): {url}", flush=True)
        else:
            threading.Thread(target=webbrowser.open, args=(url,), daemon=True).start()
        tunnel.wait()
        print("The SSH tunnel closed.")
    except KeyboardInterrupt:
        print()
    except (OSError, subprocess.TimeoutExpired):
        print("error: could not read a pairing link over SSH", file=sys.stderr)
        return 1
    finally:
        if tunnel.poll() is None:
            tunnel.terminate()
            try:
                tunnel.wait(5)
            except subprocess.TimeoutExpired:
                tunnel.kill()
                tunnel.wait()
    if args.stop_on_exit:
        print(f"Stopping the agent on {target} (it parks the arm) ...")
        return _ssh(target, remote_command(cfg["activate"], "stop"))
    return 0
