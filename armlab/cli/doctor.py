"""``armlab doctor``: check this computer and a device file; say how to fix each problem.

Read-only: nothing opens a serial port, a camera or moves an arm, and LeRobot is not imported
(only located), so the check is fast and safe while an agent is running.
"""

from __future__ import annotations

import argparse
import importlib.metadata
import importlib.util
import json
import os
import platform
import re
import sys
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath

from armlab import __version__, calibcheck, camerasetup, oscompat, paths, serialports
from armlab.hw import lerobot_compat
from armlab.installation import command

OK, WARN, FAIL = "ok", "warn", "fail"
MARK = {OK: "✓", WARN: "!", FAIL: "✗"}
ARROW = "→"
# A redirected Windows console (cp1252) cannot print the marks above.
ASCII_MARK, ASCII_ARROW = {OK: "ok", WARN: "!", FAIL: "X"}, "->"


@dataclass
class Check:
    status: str
    name: str
    detail: str
    fix: str = ""
    private_paths: tuple[str | Path, ...] = ()

    @property
    def id(self) -> str:
        """A stable key for the panel and scripts: ``follower port`` -> ``follower_port``."""
        return re.sub(r"[^a-z0-9]+", "_", self.name.lower()).strip("_")

    def to_dict(self) -> dict[str, str]:
        return {
            "id": self.id,
            "status": self.status,
            "name": self.name,
            "detail": self.detail,
            "fix": self.fix if self.status != OK else "",
        }


def _folder_check(name: str, folder: Path) -> Check:
    """Writable now, or creatable: the nearest folder that exists must accept files."""
    probe = folder if folder.exists() else next((p for p in folder.parents if p.exists()), folder)
    if probe.exists() and not probe.is_dir():  # the folder itself, or what it would be made in
        return Check(
            FAIL, name, f"{probe} is not a folder", f"move {probe} out of the way", (folder, probe)
        )
    if os.access(probe, os.W_OK):
        return Check(OK, name, str(folder), private_paths=(folder, probe))
    return Check(
        FAIL, name, f"{folder}: no write permission", f"make {probe} writable", (folder, probe)
    )


def _version(dist: str) -> str | None:
    try:
        return importlib.metadata.version(dist)
    except importlib.metadata.PackageNotFoundError:
        return None


def _has_module(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def _port_in_use(port: int) -> bool:
    return not oscompat.port_free(port)


def _python_check(py: tuple[int, int]) -> Check:
    detail = f"{platform.python_version()} ({sys.executable})"
    if py < (3, 10):
        return Check(FAIL, "Python", detail, "arm-lab needs Python 3.10 or newer")
    if py > lerobot_compat.MAX_PYTHON:
        return Check(
            WARN,
            "Python",
            f"{detail}; LeRobot does not run on it yet (mock device and `armlab connect` do)",
            f"for real arms use Python {lerobot_compat.RECOMMENDED_PYTHON}",
        )
    if py < (3, 12):
        # Supported on purpose (JetPack 6 is tied to 3.10), but new installs should not start here.
        detail += f"; LeRobot 0.4 line (Python {lerobot_compat.RECOMMENDED_PYTHON}+ gets 0.7)"
    return Check(OK, "Python", detail)


def collect(
    device_spec: str | None, *, serving_port: int | None = None, sim: bool = False
) -> list[Check]:
    out: list[Check] = []
    out.append(_python_check(sys.version_info[:2]))
    out.append(Check(OK, "armlab", __version__))
    for name, folder in (
        ("Config folder", paths.config_dir()),
        ("Data folder", paths.data_dir()),
        ("State folder", paths.state_dir()),
    ):
        out.append(_folder_check(name, folder))

    try:
        entry = paths.resolve_device(device_spec)
    except paths.DeviceNotFound as exc:
        out.append(
            Check(
                FAIL,
                "Device file",
                str(exc),
                "run `armlab setup`",
                (device_spec,) if device_spec and Path(device_spec).is_absolute() else (),
            )
        )
        return out
    from armlab.config import selected_device

    try:
        device = selected_device(entry.path, sim=sim)
    except Exception as exc:  # noqa: BLE001 - report any parse/validation error
        out.append(
            Check(
                FAIL,
                "Device file",
                f"{entry.path}: {exc}",
                "fix the file or re-run setup",
                (entry.path,),
            )
        )
        return out
    out.append(
        Check(OK, "Device file", f"{entry.name} ({entry.path})", private_paths=(entry.path,))
    )

    if not device.is_mock:
        out += _hardware_checks(device)

    port = serving_port if serving_port is not None else device.server.port
    if serving_port is not None:
        out.append(Check(OK, "Server port", f"{port} is serving this agent"))
    elif _port_in_use(port):
        out.append(
            Check(
                WARN,
                "Server port",
                f"{port} is in use (an agent may already run)",
                "`armlab status`, or set server.port / pass --port",
            )
        )
    else:
        out.append(Check(OK, "Server port", f"{port} is free"))

    out.append(_folder_check("Dataset folder", Path(device.datasets.write_root)))
    return out


def _port_check(
    role: str, arm, listed: list[serialports.SerialPort], *, sim: bool = False
) -> Check:
    name = f"{role} port"
    if not serialports.present(arm.port, listed):
        plugged = ", ".join(p.device for p in listed) or "none"
        fix = "plug in the arm's USB cable; if it moved, re-run `armlab setup --force`"
        if sim:
            fix = "move the simulated arm with the sliders in the panel, or " + fix
        found = f"{arm.port} not found (USB serial ports now: {plugged})"
        return Check(WARN if sim else FAIL, name, found, fix)
    if arm.port.startswith("/dev/") and not os.access(arm.port, os.R_OK | os.W_OK):
        fix = "give your user read/write access to the port"
        if sys.platform.startswith("linux"):
            fix = "sudo usermod -aG dialout $USER, then log out and in"
        return Check(FAIL, name, f"{arm.port}: no read/write permission", fix)
    if mismatch := serialports.serial_mismatch(arm.port, arm.usb_serial, listed):
        return Check(FAIL, name, mismatch, "check which USB cable belongs to which arm")
    detail = arm.port + (f" (USB serial {arm.usb_serial})" if arm.usb_serial else "")
    return Check(OK, name, detail)


def _hardware_checks(device) -> list[Check]:
    out: list[Check] = []
    from armlab import config

    if device.is_sim:
        available = config.sim_available()
        out.append(
            Check(
                OK if available else FAIL,
                "MuJoCo",
                "found" if available else "missing",
                config.SIM_INSTALL,
            )
        )
    real_arms = not device.is_sim or device.teleop.type != "mock"
    version = _version("lerobot") if real_arms else None
    if real_arms:
        problem = lerobot_compat.problem(version)
        if problem:
            fix = "docs/install.md: which Python and LeRobot go together, or use an existing env"
            out.append(Check(FAIL, "LeRobot", problem, fix))
        else:
            line = lerobot_compat.line_for(version)
            assert line is not None
            out.append(Check(OK, "LeRobot", f"{version} ({line.name} line)"))
            sdk = _has_module(line.motor_sdk_module)
            out.append(
                Check(
                    OK if sdk else FAIL,
                    "Motor driver",
                    f"{line.motor_sdk_pip}: {'found' if sdk else 'missing'}",
                    "" if sdk else command("pip install 'lerobot[feetech]'", "lerobot"),
                )
            )
    if device.cameras:
        cv2 = _has_module("cv2")
        out.append(
            Check(
                OK if cv2 else FAIL,
                "OpenCV",
                "found" if cv2 else "missing",
                "" if cv2 else command("pip install opencv-python-headless", "sim"),
            )
        )

    arms = [("follower", device.robot), ("leader", device.teleop)]
    if device.is_sim:
        arms = [(role, arm) for role, arm in arms if role == "leader" and arm.type != "mock"]
    listed = serialports.list_ports() if arms else []
    for role, arm in arms:
        out.append(_port_check(role, arm, listed, sim=device.is_sim))

    calib = Path(device.calibration_dir) if device.calibration_dir else None
    if calib is None:
        from armlab.cli.setup import default_calibration_dir

        calib = default_calibration_dir()
    calib_files: dict[str, Path] = {}
    for role, arm in arms:
        sub = "robots/so_follower" if role == "follower" else "teleoperators/so_leader"
        f = calib / sub / f"{arm.id}.json"
        if f.is_file():
            calib_files[role] = f
            out.append(Check(OK, f"{role} calibration", str(f), private_paths=(calib, f)))
        else:
            from armlab.calibfiles import LEGACY

            kind, old_sub = LEGACY[role]
            old = calib / kind / old_sub / f"{arm.id}.json"
            if old.is_file():  # calibrated with LeRobot 0.3 or older: 0.4+ looks elsewhere
                fix = (
                    f"copy {old} to {f} (LeRobot 0.4 and later read the new folder), or run "
                    "`armlab setup --web`, which copies it for you"
                )
            else:
                flag = "robot" if role == "follower" else "teleop"
                fix = f"calibrate with `lerobot-calibrate --{flag}.id={arm.id} ...` (LeRobot docs)"
            out.append(Check(FAIL, f"{role} calibration", f"{f} not found", fix, (calib, f, old)))
    if len(calib_files) == 2:
        diffs = calibcheck.span_differences_from_files(
            calib_files["follower"], calib_files["leader"]
        )
        if diffs:
            out.append(Check(WARN, "calibration span", "; ".join(d.message for d in diffs)))
    for key, cam in () if device.is_sim else device.cameras.items():
        if cam.path.startswith("/dev/") and not Path(cam.path).exists():
            out.append(Check(FAIL, f"camera {key}", f"{cam.path} not found", "plug in the camera"))
        elif camerasetup.is_index(
            cam.path
        ):  # macOS and Windows: an index, which only opening can check
            out.append(Check(OK, f"camera {key}", f"index {cam.path} (not opened; see the panel)"))
        else:
            private = (
                (cam.path,)
                if not cam.path.startswith("/dev/")
                and (Path(cam.path).is_absolute() or PureWindowsPath(cam.path).is_absolute())
                else ()
            )
            out.append(Check(OK, f"camera {key}", cam.path, private_paths=private))
    return out


def report(
    device_spec: str | None,
    *,
    serving_port: int | None = None,
    redact: bool = False,
    sim: bool = False,
) -> dict:
    """The same read-only checks as the CLI, with local paths masked for browser callers."""
    checks = collect(device_spec, serving_port=serving_port, sim=sim)
    rows = [c.to_dict() for c in checks]
    if redact:
        from armlab.jobs import mask_paths

        # Named, so a fix such as "make [data folder] writable" still says what to fix. The
        # full path is printed by `armlab doctor` on the agent's computer.
        labels = {
            paths.config_dir(): "[config folder]",
            paths.data_dir(): "[data folder]",
            paths.state_dir(): "[state folder]",
            sys.executable: "[python]",
            Path.home(): "~",
        }
        for row, check in zip(rows, checks, strict=True):
            for key in ("id", "name", "detail", "fix"):
                row[key] = mask_paths(row[key], *check.private_paths, labels=labels)
    return {
        "ok": not any(c.status == FAIL for c in checks),
        "failed": sum(c.status == FAIL for c in checks),
        "warnings": sum(c.status == WARN for c in checks),
        "checks": rows,
    }


def run(args: argparse.Namespace) -> int:
    if getattr(args, "json", False):
        data = report(args.device, sim=getattr(args, "sim", False))
        print(json.dumps(data, indent=2))
        return 0 if data["ok"] else 1
    checks = collect(args.device, sim=getattr(args, "sim", False))
    width = max(len(c.name) for c in checks)
    fancy = oscompat.can_print("".join(MARK.values()) + ARROW)
    mark, arrow = (MARK, ARROW) if fancy else (ASCII_MARK, ASCII_ARROW)
    pad = max(len(m) for m in mark.values())
    for c in checks:
        print(f"{mark[c.status]:<{pad}} {c.name:<{width}}  {c.detail}")
        if c.fix and c.status != OK:
            print(f"{'':<{pad}} {'':<{width}}  {arrow} {c.fix}")
    failed = sum(c.status == FAIL for c in checks)
    warned = sum(c.status == WARN for c in checks)
    print(f"\n{failed} problem(s), {warned} warning(s).")
    return 1 if failed else 0
