"""``armlab service install|uninstall|show``: optional start at boot (systemd user unit, Linux).

Not the default: an agent that always runs holds a little memory and the serial ports. Use it
on a computer dedicated to the robot. ``stop`` with systemd still parks the arm (SIGTERM).
"""

from __future__ import annotations

import argparse
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

from armlab.cli.daemon import STOP_TIMEOUT_S
from armlab.config import port_number

UNIT = "armlab.service"


def add_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("action", choices=["install", "uninstall", "show"])
    p.add_argument("--device", default=None, help="device name or YAML path")
    p.add_argument("--port", type=port_number, default=None)


def unit_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "systemd" / "user" / UNIT


def render(device: str | None, port: int | None) -> str:
    cmd = [sys.executable, "-m", "armlab.agent"]
    if device:
        cmd += ["--device", device]
    if port:
        cmd += ["--port", str(port)]
    env = "".join(
        f"Environment={k}={shlex.quote(v)}\n"
        for k, v in sorted(os.environ.items())
        if k.startswith("ARMLAB_") or k in ("HF_HOME", "HF_LEROBOT_CALIBRATION")
    )
    return f"""[Unit]
Description=arm-lab agent (web panel for LeRobot arms)
After=network.target

[Service]
ExecStart={shlex.join(cmd)}
{env}Restart=on-failure
RestartSec=5
# SIGTERM makes the agent park the arm and close any dataset; give it time
KillSignal=SIGTERM
TimeoutStopSec={STOP_TIMEOUT_S:.0f}

[Install]
WantedBy=default.target
"""


def _systemctl(*words: str) -> int:
    return subprocess.call(["systemctl", "--user", *words])


def run(args: argparse.Namespace) -> int:
    if args.action == "show":
        print(render(args.device, args.port), end="")
        return 0
    if sys.platform != "linux" or shutil.which("systemctl") is None:
        print("error: services need systemd (Linux); use `armlab start` instead", file=sys.stderr)
        return 2
    path = unit_path()
    if args.action == "install":
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(render(args.device, args.port), encoding="utf-8")
        print(f"Wrote {path}")
        code = _systemctl("daemon-reload") or _systemctl("enable", "--now", UNIT)
        if code == 0:
            print(
                "The agent now starts when you log in. To start it at boot without a login, run:"
                f"\n  loginctl enable-linger {os.environ.get('USER', '$USER')}"
                "  (add sudo if it is refused)"
                f"\nStatus: systemctl --user status {UNIT}   Logs: journalctl --user -u {UNIT}"
            )
        return code
    _systemctl("disable", "--now", UNIT)
    path.unlink(missing_ok=True)
    _systemctl("daemon-reload")
    print(f"Removed {path}")
    return 0
