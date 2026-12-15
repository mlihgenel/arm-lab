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
from pathlib import PurePosixPath

import yaml

from armlab import oscompat, paths
from armlab.cli.panel import local_opener
from armlab.config import DEFAULT_PORT, port_number
from armlab.web.sessions import PAIR_TTL_S, PANEL_PROTOCOL

# Every ssh call here: a host key must already be known and unchanged.
SSH_OPTIONS = ("-o", "ConnectTimeout=10", "-o", "StrictHostKeyChecking=yes")
SETUP_WAIT_S = 60  # a cold `armlab setup --web` imports OpenCV and uvicorn on a small computer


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
    p.add_argument(
        "--port",
        type=port_number,
        default=None,
        help=f"agent port on the remote (default {DEFAULT_PORT})",
    )
    p.add_argument(
        "--local-port", type=port_number, default=None, help="local port (default: --port)"
    )
    p.add_argument("--no-start", action="store_true", help="only tunnel; do not start the agent")
    p.add_argument(
        "--stop-on-exit", action="store_true", help="stop the remote agent (parks the arm) on exit"
    )
    p.add_argument("--no-browser", action="store_true", help="do not open a browser")
    p.add_argument(
        "--setup",
        action="store_true",
        help="set up the arms on the remote computer from this browser: runs `armlab setup --web` "
        "there instead of the agent (refuses when an agent already runs there). Ctrl-C ends it.",
    )


def _text(name: str, field: str, value, *, required: bool = False) -> str | None:
    if value is None and not required:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"remotes.yaml: {name}: {field} must be text")
    return value


def load_remotes() -> dict[str, dict]:
    """``remotes.yaml`` with every field checked, keyed by the name as text.

    The menu of ``armlab open`` and ``armlab connect`` both use this, so they always agree on
    what a name means. ``activate`` stays a shell command because this file is the user's own
    trusted configuration; nothing a browser sends ever reaches it."""
    path = paths.config_dir() / "remotes.yaml"
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except FileNotFoundError:
        return {}
    except (OSError, yaml.YAMLError) as exc:
        raise ValueError(f"{path}: cannot read ({type(exc).__name__})") from exc
    if not isinstance(raw, dict):
        raise ValueError(f"{path}: expected names with their settings")
    remotes: dict[str, dict] = {}
    for key, value in raw.items():
        name = str(key)
        if name in remotes:
            raise ValueError(f"remotes.yaml: {name!r} is listed twice")
        if value is None:
            value = {}
        if not isinstance(value, dict):
            raise ValueError(f"remotes.yaml: {name}: expected settings (ssh, device, port ...)")
        ssh = _text(name, "ssh", value.get("ssh"))
        if ssh is not None and (ssh.startswith("-") or any(c.isspace() for c in ssh)):
            raise ValueError(f"remotes.yaml: {name}: ssh is not a valid SSH host")
        port = value.get("port")
        if port is not None and (
            isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535
        ):
            raise ValueError(f"remotes.yaml: {name}: port must be a number from 1 to 65535")
        remotes[name] = {
            "ssh": ssh,
            "activate": _text(name, "activate", value.get("activate")),
            "device": _text(name, "device", value.get("device")),
            "port": port,
        }
    return remotes


def _not_found_message() -> str:
    return (
        "error: `armlab` was not found on the remote computer. Its environment is activated by "
        f"the `activate:` line of {paths.config_dir() / 'remotes.yaml'}; check that this file is "
        "the one you meant (ARMLAB_CONFIG_DIR changes it) and names this host, or pass "
        "--remote-env with the command that activates it (e.g. --remote-env 'conda activate "
        "lerobot')."
    )


def _settings(args: argparse.Namespace) -> dict:
    s = load_remotes().get(args.host) or {}
    return {
        "ssh": s.get("ssh") or args.host,
        "activate": args.remote_env if args.remote_env is not None else s.get("activate"),
        "device": args.device or s.get("device"),
        "port": int(args.port or s.get("port") or DEFAULT_PORT),
    }


def device_name(device: str) -> str:
    """The name an agent reports for ``--device``: the file's stem, however the file was given.
    The remote computer is POSIX, whatever this one is."""
    if device.endswith((".yaml", ".yml")) or "/" in device:
        return PurePosixPath(device).stem
    return device


def _remote_device(target: str, activate: str | None) -> str | None:
    """The device the remote agent runs, from ``armlab status`` there (None: cannot tell)."""
    try:
        result = subprocess.run(
            [
                "ssh",
                *SSH_OPTIONS,
                "--",
                target,
                remote_command(activate, "status"),
            ],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    match = re.search(r"\bdevice ([^\s,]+),", result.stdout)
    return match.group(1) if match else None


def remote_command(activate: str | None, *words: str) -> str:
    """Shell command for ssh: optional environment activation, then armlab."""
    cmd = shlex.join(["armlab", *words])
    return f"{activate} && {cmd}" if activate else cmd


def _ssh(target: str, command: str) -> int:
    # `--` keeps a destination from ever being read as an ssh option
    return subprocess.call(
        [
            "ssh",
            *SSH_OPTIONS,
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
            *SSH_OPTIONS,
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


def _wait_for_tunnel(
    tunnel: subprocess.Popen, port: int, seconds: float = 10, setup: bool = False
) -> bool:
    """The forwarded port answers as a compatible panel (and, with ``setup``, as the setup page:
    an agent left running there must never be taken for it)."""
    deadline = time.monotonic() + seconds
    opener = local_opener()
    while tunnel.poll() is None and time.monotonic() < deadline:
        try:
            with opener.open(f"http://127.0.0.1:{port}/api/health", timeout=0.5) as reply:
                body = json.load(reply)
                return (
                    isinstance(body, dict)
                    and body.get("panel_protocol") == PANEL_PROTOCOL
                    # An older remote does not say: then the agent check before the tunnel holds.
                    and bool(body.get("setup", setup)) == setup
                )
        except (urllib.error.HTTPError, ValueError):
            return False
        except OSError:
            time.sleep(0.1)
    return False


def run(args: argparse.Namespace) -> int:
    # Other commands (`armlab open`) build their own Namespace and know nothing of --setup.
    setup = getattr(args, "setup", False)
    if shutil.which("ssh") is None:
        print("error: ssh is not installed or not on PATH", file=sys.stderr)
        return 2
    try:
        cfg = _settings(args)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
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

    if setup and (args.no_start or args.stop_on_exit):
        print(
            "error: --setup cannot be combined with --no-start or --stop-on-exit", file=sys.stderr
        )
        return 2
    if setup:
        # An agent there holds the port (and the arms): refuse before opening anything.
        running = _remote_device(target, cfg["activate"])
        if running is not None:
            print(
                f"error: {target} runs the agent for {running!r}. Stop it there first with "
                "`armlab stop` (it parks the arm), then run `armlab connect ... --setup` again.",
                file=sys.stderr,
            )
            return 1
    if not args.no_start and not setup:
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
            print(_not_found_message(), file=sys.stderr)
            return code
        if code != 0:
            print(f"error: starting the remote agent failed (exit {code})", file=sys.stderr)
            return code

    if cfg["device"] and not args.no_start and not setup:
        running = _remote_device(target, cfg["activate"])
        wanted = device_name(cfg["device"])
        if running is not None and running != wanted:
            print(
                f"error: {target} already runs an agent for the device {running!r}, not "
                f"{wanted!r}. It is left as it is; stop it there with `armlab stop` when no "
                "recording is in progress, then connect again.",
                file=sys.stderr,
            )
            return 1

    # --setup: the tunnel is also the remote setup server's terminal. `-tt` gives it a pty, so
    # Ctrl-C reaches the server and a dropped connection hangs it up instead of leaving it behind.
    setup_command = remote_command(
        cfg["activate"], "setup", "--web", "--no-open", "--exit-when-closed", "--port", str(port)
    )
    tunnel = subprocess.Popen(
        [
            "ssh",
            "-tt" if setup else "-N",
            "-o",
            "ExitOnForwardFailure=yes",
            "-o",
            "ServerAliveInterval=15",
            "-o",
            "StrictHostKeyChecking=yes",  # same as SSH_OPTIONS, without the connect timeout
            "-L",
            f"127.0.0.1:{local}:127.0.0.1:{port}",
            "--",
            target,
            *([setup_command] if setup else []),
        ]
    )
    try:
        url = (
            _panel_link(target, cfg["activate"], port, local)
            if (
                _wait_for_tunnel(tunnel, local, SETUP_WAIT_S, setup=True)
                if setup
                else _wait_for_tunnel(tunnel, local)
            )
            else None
        )
        if url is None or tunnel.poll() is not None:
            if setup and tunnel.poll() == 127:
                print(_not_found_message(), file=sys.stderr)
                return 127
            print(
                "error: could not pair with the remote "
                + (
                    "setup page; is an agent already running there? (`armlab stop` there first)"
                    if setup
                    else "agent; check the SSH host, agent port and matching arm-lab versions"
                ),
                file=sys.stderr,
            )
            return 1
        print(f"Panel: {url.partition('#')[0]}  (Ctrl-C closes the tunnel)", flush=True)
        if args.no_browser:
            print(f"One-time link (expires in {PAIR_TTL_S} seconds): {url}", flush=True)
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
