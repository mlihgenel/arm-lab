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
import contextlib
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
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import PurePosixPath

import yaml

from armlab import oscompat, paths
from armlab.cli.daemon import START_TIMEOUT_S
from armlab.cli.launch_common import LaunchError, startup_lock, tunnel_locks
from armlab.cli.panel import local_opener
from armlab.config import DEFAULT_PORT, port_number
from armlab.web.sessions import PAIR_TTL_S, PANEL_PROTOCOL

# Every ssh call here: a host key must already be known and unchanged.
SSH_OPTIONS = ("-o", "ConnectTimeout=10", "-o", "StrictHostKeyChecking=yes")
CAPTURE_TIMEOUT_S = 30  # one short command over SSH
REMOTE_START_TIMEOUT_S = START_TIMEOUT_S + 15  # the remote start gives up first and says why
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


@dataclass(frozen=True)
class RemoteSpec:
    target: str
    activate: str | None
    device: str | None
    port: int
    local: int
    setup: bool


@dataclass
class RemoteReady:
    spec: RemoteSpec
    tunnel: subprocess.Popen
    url: str
    probe: dict


def remote_spec(args: argparse.Namespace) -> RemoteSpec:
    if shutil.which("ssh") is None:
        raise LaunchError("ssh is not installed or not on PATH", 2)
    try:
        cfg = _settings(args)
    except ValueError as exc:
        raise LaunchError(str(exc), 2) from exc
    target, port = cfg["ssh"], cfg["port"]
    if target.startswith("-") or any(c.isspace() for c in target):
        raise LaunchError(f"{target!r} is not a valid SSH host", 2)
    setup = getattr(args, "setup", False)
    if setup and (args.no_start or args.stop_on_exit):
        raise LaunchError("--setup cannot be combined with --no-start or --stop-on-exit", 2)
    return RemoteSpec(target, cfg["activate"], cfg["device"], port, args.local_port or port, setup)


def _capture(spec: RemoteSpec, *words: str, web: bool = False, timeout: float = CAPTURE_TIMEOUT_S):
    try:
        return subprocess.run(
            [
                "ssh",
                *SSH_OPTIONS,
                *(["-o", "BatchMode=yes"] if web else []),
                "--",
                spec.target,
                remote_command(spec.activate, *words),
            ],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise LaunchError(
            "Could not reach the SSH host. Check the connection and try again."
        ) from exc


def _check_ssh_result(result) -> None:
    if result.returncode == 127:
        raise LaunchError(_not_found_message(), 127)
    if result.returncode == 255:
        raise LaunchError(
            "SSH access failed. Check login, key and host verification in a terminal.", 255
        )


def _legacy_probe(spec: RemoteSpec, web: bool) -> dict:
    result = _capture(spec, "status", web=web)
    _check_ssh_result(result)
    text = result.stdout
    match = re.search(r"\bdevice (.+?), port (\d+), state (\w+)", text)
    service = re.search(r"An agent answers on port (\d+) \(state (\w+)\)", text)
    name = match.group(1) if match else None
    state = match.group(3) if match else service.group(2) if service else None
    running = True if match or service else False if result.returncode == 3 else None
    return {
        "legacy": True,
        "running": running,
        "device": name,
        "device_matches": name == spec.device
        if name and spec.device and device_name(spec.device) == spec.device
        else None,
        "port": int(match.group(2)) if match else int(service.group(1)) if service else spec.port,
        "recording": True
        if state in ("RECORDING", "RESETTING", "SAVING")
        else False
        if state in ("IDLE", "DISCONNECTED", "TELEOP") or running is False
        else None,
        "state": state,
    }


def probe_remote(spec: RemoteSpec, *, web: bool = False) -> dict:
    """Read the remote daemon's safe summary; older agents use the existing status text."""
    words = ["status", "--json", "--port", str(spec.port)]
    if spec.device:
        words += ["--device", spec.device]
    result = _capture(spec, *words, web=web)
    _check_ssh_result(result)
    if result.returncode in (0, 3):
        try:
            summary = json.loads(result.stdout.strip().splitlines()[-1])
            if (
                isinstance(summary, dict)
                and isinstance(summary.get("running"), bool)
                and (
                    isinstance(summary.get("port"), int)
                    and not isinstance(summary.get("port"), bool)
                    and 1 <= summary["port"] <= 65535
                )
            ):
                return summary
        except (ValueError, IndexError):
            pass
    # Before `status --json`, argparse rejected the options or printed status as text.
    return _legacy_probe(spec, web)


def check_probe(spec: RemoteSpec, probe: dict, *, expect_running: bool = False) -> None:
    """Refuse before making a tunnel when a known profile, port or protocol is wrong."""
    if probe.get("error"):
        raise LaunchError("The remote agent record is damaged; check it on that computer.")
    for protocol in (probe.get("panel_protocol"), probe.get("agent_protocol")):
        if protocol is not None and protocol != PANEL_PROTOCOL:
            raise LaunchError(
                "The remote agent uses an incompatible panel protocol. "
                "Check matching arm-lab versions."
            )
    running = probe.get("running")
    if running is False and probe.get("port_in_use"):
        raise LaunchError(
            f"Remote port {spec.port} is in use by another service. "
            "Check that port before starting an agent."
        )
    if spec.setup:
        if running is True:
            detail = f"{spec.target} already runs an agent or setup page. Finish the session first."
            if probe.get("recording") is False and not probe.get("setup"):
                detail += " Stop the agent there with `armlab stop` before connect --setup."
            raise LaunchError(detail)
        if running is None:
            raise LaunchError(
                "Cannot verify whether a remote agent is running. Setup was not opened."
            )
        return
    if running is True:
        if probe.get("setup") and (
            "mode" not in probe or (spec.device and probe.get("device_matches") is not True)
        ):
            raise LaunchError(
                "The remote port serves the setup page. Finish setup before opening the agent."
            )
        if probe.get("port") != spec.port:
            raise LaunchError(
                f"The agent runs on port {probe['port']}, not {spec.port}. "
                f"Pass --port {probe['port']}."
            )
        if spec.device and probe.get("device_matches") is not True:
            name = probe.get("device")
            if name is None or probe.get("device_matches") is None:
                raise LaunchError(
                    f"Device unknown on {spec.target}; cannot verify requested device "
                    f"{spec.device!r}. No tunnel was opened."
                )
            detail = (
                f"{spec.target} already runs an agent for the device {name!r}, "
                f"not {device_name(spec.device)!r}."
            )
            if probe.get("recording") is True:
                detail += " It is recording; finish or stop the recording in the panel first."
            else:
                detail += " It is left as it is. Check the device there before connecting again."
            raise LaunchError(detail)
        return
    if expect_running and running is False:
        raise LaunchError("No remote agent is running. Start it before opening a tunnel.")
    if expect_running and spec.device and running is None:
        raise LaunchError(
            "Device unknown on the remote computer; cannot verify the requested device."
        )
    if not expect_running and probe.get("profile_available") is False:
        if probe.get("setup_required"):
            if "mode" in probe and not spec.device:
                return
            raise LaunchError(
                "No device profile configured on the remote computer. "
                "Run armlab connect HOST --setup.",
                2,
            )
        raise LaunchError(
            "The remote device profile could not be read. Run armlab doctor there.", 2
        )


def remote_command(activate: str | None, *words: str) -> str:
    """Shell command for ssh: optional environment activation, then armlab. ssh reads no profile for
    a command, so without one also look where `make link` puts it, and into ~/arm-lab itself."""
    cmd = shlex.join(["armlab", *words])
    if activate:
        return f"{activate} && {cmd}"
    return f'env PATH="$PATH:$HOME/.local/bin:$HOME/arm-lab/.venv/bin" {cmd}'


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


def _panel_link(
    target: str, activate: str | None, port: int, local: int, *, web: bool = False
) -> str | None:
    command = remote_command(
        activate, "panel", "--url", "--port", str(port), "--local-port", str(local)
    )
    result = subprocess.run(
        [
            "ssh",
            *SSH_OPTIONS,
            *(["-o", "BatchMode=yes"] if web else []),
            "--",
            target,
            command,
        ],
        capture_output=True,
        text=True,
        timeout=CAPTURE_TIMEOUT_S,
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
    tunnel: subprocess.Popen, port: int, seconds: float = 10, setup: bool | None = False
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
                    and (
                        (
                            body.get("mode") in ("setup", "run")
                            and body.get("setup") == (body["mode"] == "setup")
                        )
                        if setup is None
                        else bool(body.get("setup", setup)) == setup
                    )
                )
        except (urllib.error.HTTPError, ValueError):
            return False
        except OSError:
            time.sleep(0.1)
    return False


def _close_tunnel(tunnel: subprocess.Popen) -> None:
    try:
        if tunnel.poll() is None:
            with contextlib.suppress(ProcessLookupError):
                tunnel.terminate()
            try:
                tunnel.wait(5)
            except subprocess.TimeoutExpired:
                with contextlib.suppress(ProcessLookupError):
                    tunnel.kill()
                tunnel.wait()
    finally:
        stdin = getattr(tunnel, "stdin", None)
        if stdin is not None:
            stdin.close()


def _pair_remote(
    spec: RemoteSpec, tunnel: subprocess.Popen, *, web: bool, allow_setup: bool = False
) -> str:
    try:
        ready = (
            _wait_for_tunnel(tunnel, spec.local, SETUP_WAIT_S, setup=True)
            if spec.setup
            else _wait_for_tunnel(tunnel, spec.local, setup=None)
            if allow_setup
            else _wait_for_tunnel(tunnel, spec.local)
        )
        url = (
            _panel_link(spec.target, spec.activate, spec.port, spec.local, web=web)
            if ready
            else None
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise LaunchError("Could not read a pairing link over SSH.") from exc
    if url is None or tunnel.poll() is not None:
        if spec.setup and tunnel.poll() == 127:
            raise LaunchError(_not_found_message(), 127)
        detail = (
            "setup page; is an agent already running there? (`armlab stop` there first)"
            if spec.setup
            else "agent; check the SSH host, agent port and matching arm-lab versions"
        )
        raise LaunchError(f"Could not pair with the remote {detail}")
    return url


@contextlib.contextmanager
def open_connection(args: argparse.Namespace, *, web: bool = False) -> Iterator[RemoteReady]:
    """Open/own a tunnel. CLI and launcher pair the same way; always release owned processes."""
    spec = remote_spec(args)
    with contextlib.ExitStack() as lifetime:
        with startup_lock():
            lifetime.enter_context(tunnel_locks(spec.target, spec.port, spec.local))
            # Fail before starting anything on the remote computer.
            if not _port_free(spec.local):
                raise LaunchError(
                    f"local port {spec.local} is in use (an old tunnel or a local agent?); "
                    "pass --local-port"
                )
            probe = probe_remote(spec, web=web)
            if web and probe.get("running") is None:
                raise LaunchError(
                    "Remote status could not be verified. Check the SSH host in a terminal."
                )
            check_probe(spec, probe, expect_running=args.no_start)
            if not args.no_start and not spec.setup and probe.get("running") is not True:
                words = ["start", "--port", str(spec.port)]
                if spec.device:
                    words += ["--device", spec.device]
                print(f"Starting the agent on {spec.target} ...", flush=True)
                try:
                    if web:
                        result = _capture(spec, *words, web=True, timeout=REMOTE_START_TIMEOUT_S)
                        _check_ssh_result(result)
                        code = result.returncode
                    else:
                        code = _ssh(spec.target, remote_command(spec.activate, *words))
                except KeyboardInterrupt:
                    raise LaunchError(
                        "Interrupted while starting the agent; "
                        "it may still be starting on the remote.",
                        130,
                    ) from None
                if code == 127:
                    raise LaunchError(_not_found_message(), code)
                if code == 255:
                    raise LaunchError(
                        "SSH access failed. Check login and host verification in a terminal.", code
                    )
                if code != 0:
                    raise LaunchError(f"Starting the remote agent failed (exit {code}).", code)
                # A concurrent start on the remote host may have reused a different daemon.
                probe = probe_remote(spec, web=web)
                if web and probe.get("running") is None:
                    raise LaunchError(
                        "Remote status could not be verified after start. No tunnel was opened."
                    )
                check_probe(spec, probe, expect_running=True)
            if not spec.setup:
                name = probe.get("device") or "unknown device"
                version = probe.get("agent_version") or probe.get("version") or "unknown"
                print(f"Remote device: {name} on {spec.target} (version {version})", flush=True)
            # A setup server lives in the ssh terminal, so closing its tunnel ends that setup.
            setup_command = remote_command(
                spec.activate,
                "setup",
                "--web",
                "--no-open",
                "--exit-when-closed",
                "--port",
                str(spec.port),
            )
            try:
                tunnel = subprocess.Popen(
                    [
                        "ssh",
                        "-tt" if spec.setup else "-N",
                        "-o",
                        "ExitOnForwardFailure=yes",
                        "-o",
                        "ServerAliveInterval=15",
                        "-o",
                        "StrictHostKeyChecking=yes",
                        "-o",
                        "ConnectTimeout=10",
                        *(["-o", "BatchMode=yes"] if web else []),
                        "-L",
                        f"127.0.0.1:{spec.local}:127.0.0.1:{spec.port}",
                        "--",
                        spec.target,
                        *([setup_command] if spec.setup else []),
                    ],
                    **(
                        {"stdin": subprocess.PIPE if spec.setup else subprocess.DEVNULL}
                        if web
                        else {}
                    ),
                )
            except OSError as exc:
                raise LaunchError("Could not start the SSH tunnel.") from exc
            lifetime.callback(_close_tunnel, tunnel)
            url = _pair_remote(
                spec,
                tunnel,
                web=web,
                allow_setup="mode" in probe and (not spec.device or probe.get("setup") is True),
            )
        yield RemoteReady(spec, tunnel, url, probe)


def run(args: argparse.Namespace) -> int:
    try:
        with open_connection(args) as connection:
            print(
                f"Panel: {connection.url.partition('#')[0]}  (Ctrl-C closes the tunnel)", flush=True
            )
            if args.no_browser:
                print(
                    f"One-time link (expires in {PAIR_TTL_S} seconds): {connection.url}", flush=True
                )
            else:
                threading.Thread(
                    target=webbrowser.open, args=(connection.url,), daemon=True
                ).start()
            try:
                connection.tunnel.wait()
                print("The SSH tunnel closed.")
            except KeyboardInterrupt:
                print()
    except LaunchError as exc:
        text = str(exc)
        print(text if text.startswith("error:") else f"error: {text}", file=sys.stderr)
        return exc.code
    except OSError:
        print("error: the SSH tunnel failed", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nInterrupted while opening the tunnel.")
        return 130
    if args.stop_on_exit:
        spec = connection.spec
        print(f"Stopping the agent on {spec.target} (it parks the arm) ...")
        return _ssh(spec.target, remote_command(spec.activate, "stop"))
    return 0
