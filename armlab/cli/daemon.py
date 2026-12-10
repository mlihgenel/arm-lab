"""Run the agent in the background: ``armlab start|stop|restart|status|logs``.

The agent runs with the Python that runs this command (the same environment, conda or venv), in
its own session so closing the SSH connection does not stop it. Pid and console output live in
the state folder (``armlab.paths.state_dir``).
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from armlab import paths

START_TIMEOUT_S = 30.0


def add_start_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("--device", default=None, help="device name or YAML path")
    p.add_argument("--port", type=int, default=None, help="override server.port")
    p.add_argument("--safety", default=None, help="safety YAML")


def pid_file() -> Path:
    return paths.state_dir() / "agent.json"


def console_log() -> Path:
    return paths.default_log_dir() / "agent-console.log"


def _read_pid() -> dict | None:
    try:
        info = json.loads(pid_file().read_text())
        os.kill(int(info["pid"]), 0)
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return info


def status_json(port: int, timeout: float = 2.0) -> dict | None:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=timeout) as r:
            return json.load(r)
    except (OSError, ValueError):
        return None


def _resolve(args: argparse.Namespace) -> tuple[paths.DeviceEntry, int]:
    from armlab.config import load_device

    entry = paths.resolve_device(args.device)
    port = args.port or load_device(entry.path).server.port
    return entry, port


def start(args: argparse.Namespace) -> int:
    running = _read_pid()
    if running:
        print(f"Agent already running (pid {running['pid']}, port {running['port']}).")
        return 0
    try:
        entry, port = _resolve(args)
    except (paths.DeviceNotFound, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    existing = status_json(port, timeout=0.5)
    if existing is not None:
        if existing.get("type") == "status":  # an agent started some other way (service?)
            print(f"An agent already answers on port {port} (state {existing.get('state')}).")
            return 0
        print(f"error: something else answers on port {port}; pass --port", file=sys.stderr)
        return 1
    cmd = [sys.executable, "-m", "armlab.agent", "--device", str(entry.path), "--port", str(port)]
    if args.safety:
        cmd += ["--safety", str(args.safety)]
    log = console_log()
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("w") as out:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    pid_file().parent.mkdir(parents=True, exist_ok=True)
    pid_file().write_text(json.dumps({"pid": proc.pid, "port": port, "device": entry.name}))
    end = time.monotonic() + START_TIMEOUT_S
    while time.monotonic() < end:
        if proc.poll() is not None:
            pid_file().unlink(missing_ok=True)
            print("error: the agent exited while starting:", file=sys.stderr)
            print(_tail(log, 20), file=sys.stderr)
            return 1
        if status_json(port, timeout=0.5) is not None:
            print(f"Agent running (pid {proc.pid}, device {entry.name}, http://127.0.0.1:{port}).")
            return 0
        time.sleep(0.3)
    print(f"warning: no answer on port {port} after {START_TIMEOUT_S:.0f} s; see {log}")
    return 1


def stop(args: argparse.Namespace) -> int:
    info = _read_pid()
    if not info:
        pid_file().unlink(missing_ok=True)
        print("Agent is not running.")
        return 0
    pid = int(info["pid"])
    print(f"Stopping agent (pid {pid}); it parks the arm before exiting...")
    os.kill(pid, signal.SIGTERM)
    end = time.monotonic() + getattr(args, "timeout", 90)
    while time.monotonic() < end:
        try:
            reaped = os.waitpid(pid, os.WNOHANG)[0] == pid  # our own child (tests): reap it
        except ChildProcessError:
            reaped = False  # started by an earlier `armlab start`: not our child
        try:
            if reaped:
                raise ProcessLookupError(pid)
            os.kill(pid, 0)
        except OSError:
            pid_file().unlink(missing_ok=True)
            print("Stopped.")
            return 0
        time.sleep(0.3)
    print("warning: the agent did not exit in time; sending SIGKILL", file=sys.stderr)
    os.kill(pid, signal.SIGKILL)
    pid_file().unlink(missing_ok=True)
    return 1


def restart(args: argparse.Namespace) -> int:
    stop(argparse.Namespace(timeout=90))
    return start(args)


def status(args: argparse.Namespace) -> int:
    info = _read_pid()
    if not info:
        try:
            _, port = _resolve(argparse.Namespace(device=None, port=None))
        except (paths.DeviceNotFound, ValueError):
            port = None  # no device configured here: nothing to look for
        snap = status_json(port, timeout=0.5) if port else None
        if snap is not None and snap.get("type") == "status":
            print(
                f"An agent answers on port {port} (state {snap.get('state')}); it was not "
                "started by `armlab start` (a service, or by hand)."
            )
            return 0
        print("Agent is not running (start it with `armlab start`).")
        return 3
    snap = status_json(int(info["port"]))
    state = snap.get("state") if snap else "not answering"
    print(
        f"Agent running: pid {info['pid']}, device {info['device']}, port {info['port']}, "
        f"state {state}"
    )
    return 0


def logs(args: argparse.Namespace) -> int:
    path = paths.default_log_dir() / "agent.log"
    if not path.exists():
        path = console_log()
    if not path.exists():
        print(f"No log yet in {paths.default_log_dir()}.")
        return 1
    print(_tail(path, args.lines))
    if args.follow:
        with path.open() as f:
            f.seek(0, os.SEEK_END)
            try:
                while True:
                    line = f.readline()
                    if line:
                        print(line, end="")
                    else:
                        time.sleep(0.3)
            except KeyboardInterrupt:
                pass
    return 0


def _tail(path: Path, n: int) -> str:
    try:
        return "\n".join(path.read_text(errors="replace").splitlines()[-n:])
    except OSError:
        return ""
