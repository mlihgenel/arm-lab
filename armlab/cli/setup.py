"""``armlab setup``: write a device file for one follower + leader pair (docs/configuration.md).

Finds the arms the way ``lerobot-find-port`` does (unplug one cable, see which port disappears),
lists cameras and the calibration ids LeRobot already has, and writes an annotated
``<config>/devices/<name>.yaml``. Every question has a flag, so it also runs non-interactively.
Nothing here opens a serial port or moves an arm.
"""

from __future__ import annotations

import argparse
import glob
import os
import sys
from collections.abc import Callable
from pathlib import Path

import yaml

from armlab import oscompat, paths, serialports

Ask = Callable[[str], str]


def add_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("--name", default=None, help="device name (default: so101)")
    p.add_argument("--follower-port", default=None)
    p.add_argument("--leader-port", default=None)
    p.add_argument("--follower-id", default=None, help="follower calibration id")
    p.add_argument("--leader-id", default=None, help="leader calibration id")
    p.add_argument("--calibration-dir", default=None, help="LeRobot calibration folder")
    p.add_argument("--camera", default=None, help="camera path or index, or 'none'")
    p.add_argument("--force", action="store_true", help="overwrite an existing device file")
    p.add_argument(
        "--yes", action="store_true", help="never ask; fail if a required value is missing"
    )


# ------------------------------------------------------------------------------ discovery


def serial_ports() -> list[str]:
    """USB serial ports, named as the device file stores them (armlab/serialports.py)."""
    return [p.device for p in serialports.list_ports()]


def usb_serial(port: str) -> str | None:
    found = serialports.find(port)
    return found.serial_number if found else None


def cameras() -> list[str]:
    """Linux cameras by stable path. macOS and Windows have no such list: use an index."""
    found = sorted(glob.glob("/dev/v4l/by-id/*-video-index0"))
    return found or sorted(glob.glob("/dev/v4l/by-path/*-video-index0"))


def default_calibration_dir() -> Path:
    """LeRobot's default (HF_LEROBOT_CALIBRATION, else <HF_HOME>/lerobot/calibration)."""
    if os.environ.get("HF_LEROBOT_CALIBRATION"):
        return Path(os.environ["HF_LEROBOT_CALIBRATION"]).expanduser()
    hf_home = Path(os.environ.get("HF_HOME", Path.home() / ".cache" / "huggingface"))
    return hf_home.expanduser() / "lerobot" / "calibration"


def calibration_ids(calib_dir: Path, kind: str, name: str) -> list[str]:
    return sorted(p.stem for p in (calib_dir / kind / name).glob("*.json"))


# ------------------------------------------------------------------------------ prompts


class SetupError(Exception):
    pass


def _choose(ask: Ask | None, label: str, options: list[str], default: str | None) -> str:
    if ask is None:
        if default is None:
            raise SetupError(f"{label}: no value given (pass the flag or run without --yes)")
        return default
    if options:
        for i, opt in enumerate(options, 1):
            print(f"  {i}) {opt}")
    hint = f" [{default}]" if default else ""
    answer = ask(f"{label}{hint}: ").strip()
    if not answer:
        if default is None:
            raise SetupError(f"{label}: a value is required")
        return default
    if answer.isdigit() and options and 1 <= int(answer) <= len(options):
        return options[int(answer) - 1]
    return answer


def find_arm_ports(ask: Ask) -> tuple[str, str]:
    """Unplug-and-see: the port that disappears belongs to the arm that was unplugged."""
    before = set(serial_ports())
    if len(before) < 2:
        raise SetupError(
            f"found {len(before)} serial port(s); plug in both arms' USB cables "
            "(and power) and run setup again"
        )
    print(f"Found {len(before)} serial ports.")
    ask("Unplug the USB cable of the FOLLOWER arm (the one that moves), then press Enter ")
    gone = before - set(serial_ports())
    if len(gone) != 1:
        raise SetupError(f"expected one port to disappear, saw {len(gone)}; try again")
    follower = gone.pop()
    ask("Plug it back in, then press Enter ")
    rest = sorted(set(serial_ports()) - {follower})
    if follower not in serial_ports():
        raise SetupError("the follower port did not come back; check the cable")
    if len(rest) == 1:
        return follower, rest[0]
    ask("Now unplug the USB cable of the LEADER arm (the one you move by hand), then press Enter ")
    gone = set(rest) - set(serial_ports())
    if len(gone) != 1:
        raise SetupError(f"expected one port to disappear, saw {len(gone)}; try again")
    leader = gone.pop()
    ask("Plug it back in, then press Enter ")
    return follower, leader


# ------------------------------------------------------------------------------ output


def render(
    name: str,
    follower: tuple[str, str],
    leader: tuple[str, str],
    calib_dir: str,
    camera: str | None,
    serials: tuple[str | None, str | None] = (None, None),
) -> str:
    """Annotated device file. Values are dumped with YAML quoting."""

    def q(v: str) -> str:
        return yaml.safe_dump(v, default_style=None).strip().removesuffix("\n...")

    def serial(v: str | None) -> str:
        if v:
            return f"  usb_serial: {q(v)} # this USB adapter; a swapped cable is refused\n"
        return "  # usb_serial: ... # the adapter's serial number, if it has one\n"

    cam = (
        f"""cameras: # the first camera is shown in the panel and recorded
  front:
    type: opencv
    path: {q(camera)} # a device path or an index such as "0"
    width: 640
    height: 480
    fps: 30
    # fourcc: YUYV # set only if your camera needs it
"""
        if camera
        else "cameras: {} # add one later: see docs/configuration.md\n"
    )
    return f"""# Device file written by `armlab setup`. Reference: docs/configuration.md
name: {q(name)}

robot: # follower arm
  type: so101_follower
  id: {q(follower[1])} # calibration: <calibration_dir>/robots/so_follower/<id>.json
  port: {q(follower[0])}
  expected_voltage: [11.0, 13.5] # 12 V supply; outside this range the ports may be swapped
  max_relative_target: 10 # max change per control tick (normalised units)
  disable_torque_on_disconnect: true
{serial(serials[0])}
teleop: # leader arm
  type: so101_leader
  id: {q(leader[1])} # calibration: <calibration_dir>/teleoperators/so_leader/<id>.json
  port: {q(leader[0])}
  expected_voltage: [4.5, 6.0] # 5 V supply
{serial(serials[1])}
calibration_dir: {q(calib_dir)}

{cam}
preview:
  width: 320 # JPEG width in the panel (320 or 640, switchable live)
  quality: 70
  fps: 30 # upper limit; lower it to save CPU and bandwidth
  during_recording: normal # off | low | normal

datasets:
  # write_root: ~/datasets # default: {paths.default_datasets_dir()}
  read_roots: [] # extra folders whose LeRobot datasets are listed in the panel

server:
  host: 127.0.0.1 # loopback only; use `armlab connect` from another computer
  port: 8000
"""


def run(args: argparse.Namespace, ask: Ask | None = None) -> int:
    interactive = not args.yes and sys.stdin.isatty()
    if ask is None and interactive:
        ask = input
    if args.yes:
        ask = None
    try:
        path = _run(args, ask)
    except SetupError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except (KeyboardInterrupt, EOFError):
        print("\nCancelled; nothing was written.", file=sys.stderr)
        return 130
    print(f"\nWrote {path}")
    print("Next: `armlab doctor` to check it, then `armlab serve` (or `armlab start`).")
    return 0


def _run(args: argparse.Namespace, ask: Ask | None) -> Path:
    from armlab.config import load_device

    name = args.name or _choose(ask, "Device name", [], "so101")
    path = paths.devices_dir() / f"{name}.yaml"
    if path.exists() and not args.force:
        raise SetupError(f"{path} exists; pass --force to overwrite or choose another --name")

    follower_port, leader_port = args.follower_port, args.leader_port
    if not (follower_port and leader_port):
        if ask is None:
            raise SetupError("--follower-port and --leader-port are required with --yes")
        follower_port, leader_port = find_arm_ports(ask)
    print(f"Follower: {follower_port}\nLeader:   {leader_port}")

    calib_dir = Path(args.calibration_dir or default_calibration_dir()).expanduser()
    f_ids = calibration_ids(calib_dir, "robots", "so_follower")
    l_ids = calibration_ids(calib_dir, "teleoperators", "so_leader")
    if not (f_ids or l_ids):
        print(f"No calibration files in {calib_dir}. Calibrate with `lerobot-calibrate` later.")
    follower_id = args.follower_id or _choose(
        ask, "Follower calibration id", f_ids, f_ids[0] if len(f_ids) == 1 else "follower_arm"
    )
    leader_id = args.leader_id or _choose(
        ask, "Leader calibration id", l_ids, l_ids[0] if len(l_ids) == 1 else "leader_arm"
    )

    camera = args.camera
    if camera is None:
        cams = cameras()
        if ask is None:
            camera = cams[0] if len(cams) == 1 else "none"
        else:
            if cams:
                print("Cameras:")
            else:
                print("No camera listed (macOS and Windows have no list): 0 is the first camera.")
            camera = _choose(
                ask, "Camera (path, index or 'none')", cams, cams[0] if cams else "none"
            )
    camera = None if camera.lower() == "none" else camera

    serials = (usb_serial(follower_port), usb_serial(leader_port))
    if all(serials) and serials[0] == serials[1]:
        serials = (None, None)  # two adapters with one serial number cannot tell the arms apart
    text = render(
        name,
        (follower_port, follower_id),
        (leader_port, leader_id),
        str(calib_dir),
        camera,
        serials,
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".yaml.tmp")
    tmp.write_text(text, encoding="utf-8")
    try:
        load_device(tmp)  # validate before it replaces anything
    except Exception as exc:
        tmp.unlink(missing_ok=True)
        raise SetupError(f"the generated file is not valid: {exc}") from exc
    oscompat.replace(tmp, path)

    config_file = paths.config_dir() / "config.yaml"
    current = {}
    if config_file.is_file():
        current = yaml.safe_load(config_file.read_text(encoding="utf-8")) or {}
    if not current.get("default_device"):
        current["default_device"] = name
        config_file.write_text(yaml.safe_dump(current, sort_keys=False), encoding="utf-8")
        print(f"Default device: {name} ({config_file})")
    return path
