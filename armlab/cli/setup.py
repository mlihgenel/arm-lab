"""``armlab setup``: write a device file for one follower + leader pair (docs/configuration.md).

Finds the arms the way ``lerobot-find-port`` does (unplug one cable, see which port disappears),
lists cameras and the calibration ids LeRobot already has, and writes an annotated
``<config>/devices/<name>.yaml``. Every question has a flag, so it also runs non-interactively.
Nothing here opens a serial port or moves an arm.
"""

from __future__ import annotations

import argparse
import copy
import dataclasses
import datetime
import glob
import os
import re
import shutil
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

import yaml

from armlab import camerasetup, oscompat, paths, portsetup, serialports
from armlab.camerasetup import CameraDraft
from armlab.config import DEFAULT_PORT, DeviceConfig
from armlab.serialports import SerialPort

Ask = Callable[[str], str]


def add_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("--name", default=None, help="device name (default: so101)")
    p.add_argument("--follower-port", default=None)
    p.add_argument("--leader-port", default=None)
    p.add_argument("--follower-id", default=None, help="follower calibration id")
    p.add_argument("--leader-id", default=None, help="leader calibration id")
    p.add_argument("--calibration-dir", default=None, help="LeRobot calibration folder")
    p.add_argument(
        "--camera",
        action="append",
        default=None,
        metavar="[NAME=]PATH",
        help="a camera path or index, or 'none'. Repeat for more cameras, naming them "
        "(--camera front=/dev/v4l/by-id/... --camera wrist=1). The first is the primary one.",
    )
    p.add_argument("--camera-size", default="640x480", help="width x height (default 640x480)")
    p.add_argument("--camera-fps", type=int, default=30, help="frames per second (default 30)")
    p.add_argument("--force", action="store_true", help="overwrite an existing device file")
    p.add_argument(
        "--web",
        action="store_true",
        help="set up in the browser (a panel without an arm) instead of the terminal",
    )
    p.add_argument("--port", type=int, default=None, help="with --web: panel port (default 8000)")
    p.add_argument("--no-open", action="store_true", help="with --web: do not open the browser")
    p.add_argument("--mock", action="store_true", help="with --web: pretend ports and cameras")
    p.add_argument("--exit-when-closed", action="store_true", help=argparse.SUPPRESS)
    p.add_argument(
        "--yes", action="store_true", help="never ask; fail if a required value is missing"
    )


# ------------------------------------------------------------------------------ discovery


def serial_ports() -> Sequence[SerialPort | str]:
    """Take one snapshot of the USB ports and their identities."""
    return serialports.list_ports()


def usb_serial(port: str) -> str | None:
    found = serialports.find(port)
    return found.serial_number if found else None


def _v4l_links(folder: str) -> list[str]:
    """The first video node of every camera under /dev/v4l/by-id or /dev/v4l/by-path."""
    return sorted(glob.glob(f"/dev/v4l/{folder}/*-video-index0"))


def cameras() -> list[str]:
    """Linux cameras by stable path. macOS and Windows have no such list: use an index."""
    if not sys.platform.startswith("linux"):
        return []
    return _v4l_links("by-id") or _v4l_links("by-path")


def default_calibration_dir() -> Path:
    """LeRobot's calibration root, by LeRobot's own rules (armlab/calibfiles.py)."""
    from armlab.calibfiles import lerobot_root

    return lerobot_root()


def calibration_ids(calib_dir: Path, kind: str, name: str) -> list[str]:
    return sorted(p.stem for p in (calib_dir / kind / name).glob("*.json"))


# ------------------------------------------------------------------------------ prompts


DEVICE_NAME_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*")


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
    if camerasetup.is_index(answer) and options and 1 <= int(answer) <= len(options):
        return options[int(answer) - 1]
    return answer


def _scan_ports() -> tuple[SerialPort, ...]:
    # Name-only discovery can still supply a serial lookup separately.
    ports = (
        item if isinstance(item, SerialPort) else SerialPort(item, usb_serial(item), "")
        for item in serial_ports()
    )
    return portsetup.candidate_ports(ports, key=serialports.port_key)


def _unplugged(
    before: tuple[SerialPort, ...], role: str, after: tuple[SerialPort, ...] | None = None
) -> SerialPort:
    delta = portsetup.unplug_delta(
        before, _scan_ports() if after is None else after, key=serialports.port_key
    )
    if len(delta.removed) != 1:
        raise SetupError(f"expected one port to disappear, saw {len(delta.removed)}; try again")
    if delta.added:
        raise SetupError(f"serial ports changed while identifying the {role}; try again")
    (port,) = delta.removed
    if port.serial_number and sum(p.serial_number == port.serial_number for p in before) > 1:
        # Two boards with the same serial can only be identified by their unchanged paths.
        return SerialPort(port.device, None, port.description)
    return port


def _returned_port(expected: SerialPort, ports: tuple[SerialPort, ...], role: str) -> SerialPort:
    match = portsetup.compare_identity(expected, ports, key=serialports.port_key)
    if match.status == "missing":
        raise SetupError(f"the {role} port did not come back; check the cable")
    if match.status in ("mismatch", "ambiguous") or match.port is None:
        raise SetupError(f"the {role} USB adapter could not be verified; check the cable")
    return match.port


def _identify_arm_ports(ask: Ask) -> tuple[SerialPort, SerialPort]:
    before = _scan_ports()
    if len(before) < 2:
        raise SetupError(
            f"found {len(before)} serial port(s); plug in both arms' USB cables "
            "(and power) and run setup again"
        )
    print(f"Found {len(before)} serial ports.")
    ask("Unplug the USB cable of the FOLLOWER arm (the one that moves), then press Enter ")
    removed = _unplugged(before, "follower")
    ask("Plug it back in, then press Enter ")
    returned = _scan_ports()
    follower = _returned_port(removed, returned, "follower")
    if len(before) == len(returned) == 2:
        # The existing two-port flow only uses the other adapter from the first scan.
        (other,) = [
            p
            for p in before
            if serialports.port_key(p.device) != serialports.port_key(removed.device)
        ]
        if other.serial_number and other.serial_number == follower.serial_number:
            other = SerialPort(other.device, None, other.description)
        leader = _returned_port(other, returned, "leader")
    else:
        ask(
            "Now unplug the USB cable of the LEADER arm (the one you move by hand), "
            "then press Enter "
        )
        leader = _unplugged(returned, "leader")
        if serialports.port_key(leader.device) == serialports.port_key(follower.device):
            raise SetupError("the follower was unplugged instead of the leader; try again")
        ask("Plug it back in, then press Enter ")
        returned = _scan_ports()
        follower = _returned_port(follower, returned, "follower")
        leader = _returned_port(leader, returned, "leader")
    f_serial, l_serial = _validate_roles(follower.device, leader.device, returned)
    return (
        SerialPort(follower.device, f_serial, follower.description),
        SerialPort(leader.device, l_serial, leader.description),
    )


def _validate_roles(
    follower: str, leader: str, ports: tuple[SerialPort, ...] = ()
) -> tuple[str | None, str | None]:
    try:
        return portsetup.validate_roles(follower, leader, ports, key=serialports.port_key)
    except ValueError as exc:
        raise SetupError(str(exc)) from exc


def _camera_links() -> dict[str, str]:
    """Linux by-id / by-path links and where they point (empty elsewhere)."""
    links: dict[str, str] = {}
    if not sys.platform.startswith("linux"):
        return links  # no such links: a camera is an index
    for folder in ("by-id", "by-path"):
        for link in _v4l_links(folder):
            links[link] = os.path.realpath(link)
    return links


def _choose_cameras(args: argparse.Namespace, ask: Ask | None) -> list[CameraDraft]:
    """The cameras of the new device file. Nothing is opened: see armlab/camerasetup.py."""
    try:
        size = camerasetup.parse_size(_given(getattr(args, "camera_size", None), "640x480"))
        fps = _given(getattr(args, "camera_fps", None), 30)
        specs = args.camera
        if isinstance(specs, str):
            specs = [specs]
        if specs is None:
            specs = _ask_cameras(ask)
        specs = [spec for spec in specs if spec.strip().lower() != "none"]
        drafts = [
            camerasetup.parse_camera(spec, first=i == 0, size=size, fps=fps)
            for i, spec in enumerate(specs)
        ]
        if not sys.platform.startswith("linux"):
            for draft in drafts:
                if draft.path.startswith("/dev/"):
                    raise camerasetup.CameraSetupError(
                        f"camera {draft.name!r}: on macOS and Windows a camera is an index such "
                        f"as 0, not {draft.path!r} (`/dev/...` paths exist only on Linux)"
                    )
        links = _camera_links()
        fixed = []
        for draft in drafts:
            stable = camerasetup.stable_path(draft.path, links)
            if stable:
                print(
                    f"note: {draft.path} can change between reboots; using {stable} "
                    f"for camera {draft.name!r}"
                )
                draft = dataclasses.replace(draft, path=stable)
            fixed.append(draft)
        return camerasetup.validate(fixed)
    except camerasetup.CameraSetupError as exc:
        raise SetupError(str(exc)) from exc


def _given(value, default):
    """A value the user did give (0 included), else the default."""
    return default if value is None else value


def _ask_cameras(ask: Ask | None) -> list[str]:
    cams = cameras()
    if ask is None:
        return [cams[0]] if len(cams) == 1 else []
    if cams:
        print("Cameras:")
    else:
        print("No camera listed (macOS and Windows have no list): 0 is the first camera.")
    first = _choose(ask, "Camera (path, index or 'none')", cams, cams[0] if cams else "none")
    if first.strip().lower() == "none":
        return []
    chosen = [first]
    while len(chosen) < camerasetup.MAX_CAMERAS:
        more = ask("Another camera? NAME=PATH (empty to finish): ").strip()
        if not more:
            break
        chosen.append(more)
    return chosen


# ------------------------------------------------------------------------------ output


def render(
    name: str,
    follower: tuple[str, str],
    leader: tuple[str, str],
    calib_dir: str,
    cameras: list[CameraDraft],
    serials: tuple[str | None, str | None] = (None, None),
    *,
    mock: bool = False,
) -> str:
    """Annotated device file. Values are dumped with YAML quoting."""

    def q(v: str) -> str:
        return yaml.safe_dump(v, default_style=None).strip().removesuffix("\n...")

    def serial(v: str | None) -> str:
        if v:
            return f"  usb_serial: {q(v)} # this USB adapter; a swapped cable is refused\n"
        return "  # usb_serial: ... # the adapter's serial number, if it has one\n"

    camera_type = "mock" if mock else "opencv"
    follower_type = "mock" if mock else "so101_follower"
    leader_type = "mock" if mock else "so101_leader"
    if cameras:
        lines = ["cameras: # the first camera is shown in the panel; all of them are recorded\n"]
        for cam in cameras:
            lines.append(
                f"  {q(cam.name)}:\n    type: {camera_type}\n"
                f'    path: {q(cam.path)} # a device path or an index such as "0"\n'
                f"    width: {cam.width}\n    height: {cam.height}\n    fps: {cam.fps}\n"
                + (
                    f"    fourcc: {q(cam.fourcc)} # the pixel format this mode was measured with\n"
                    if cam.fourcc
                    else "    # fourcc: YUYV # set only if your camera needs it\n"
                )
            )
        cam_text = "".join(lines)
    else:
        cam_text = "cameras: {} # add one later: see docs/configuration.md\n"
    return f"""# Device file written by `armlab setup`. Reference: docs/configuration.md
name: {q(name)}

robot: # follower arm
  type: {follower_type}
  id: {q(follower[1])} # calibration: <calibration_dir>/robots/so_follower/<id>.json
  port: {q(follower[0])}
  expected_voltage: [11.0, 13.5] # 12 V supply; outside this range the ports may be swapped
  max_relative_target: 10 # max change per control tick (degrees)
  disable_torque_on_disconnect: true
{serial(serials[0])}
teleop: # leader arm
  type: {leader_type}
  id: {q(leader[1])} # calibration: <calibration_dir>/teleoperators/so_leader/<id>.json
  port: {q(leader[0])}
  expected_voltage: [4.5, 6.0] # 5 V supply
{serial(serials[1])}
calibration_dir: {q(calib_dir)}

{cam_text}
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
  port: {DEFAULT_PORT}
"""


def run(args: argparse.Namespace, ask: Ask | None = None) -> int:
    if getattr(args, "web", False):
        from armlab.setupserver import serve

        return serve(args)
    if getattr(args, "mock", False) or getattr(args, "no_open", False):
        print("error: --mock and --no-open only work with --web", file=sys.stderr)
        return 2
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
    name = args.name or _choose(ask, "Device name", [], "so101")
    if not DEVICE_NAME_RE.fullmatch(name) or name.lower().endswith((".yaml", ".yml", ".rest")):
        # A name with a slash would be read as a path, and no command could find the device.
        raise SetupError(
            f"{name!r} is not a device name: use letters, digits, - and _ (no slash, no .yaml)"
        )
    path = paths.devices_dir() / f"{name}.yaml"
    if path.exists() and not args.force:
        raise SetupError(f"{path} exists; pass --force to overwrite or choose another --name")

    follower_port, leader_port = args.follower_port, args.leader_port
    if not (follower_port and leader_port):
        if ask is None:
            raise SetupError("--follower-port and --leader-port are required with --yes")
        identified = _identify_arm_ports(ask)
        follower_port, leader_port = (port.device for port in identified)
    else:
        # Explicit ports remain valid for offline setup. Lock any USB identity seen now.
        _validate_roles(follower_port, leader_port)
        saved = _validate_roles(follower_port, leader_port, _scan_ports())
        identified = tuple(
            SerialPort(port, usb, "")
            for port, usb in zip((follower_port, leader_port), saved, strict=True)
        )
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

    drafts = _choose_cameras(args, ask)

    current = _scan_ports()
    for role, port in zip(("follower", "leader"), identified, strict=True):
        if port.serial_number:
            match = portsetup.compare_identity(port, current, key=serialports.port_key)
            if match.status != "match":
                raise SetupError(f"the {role} serial port changed during setup; try again")
    return write_device_file(
        name,
        (follower_port, follower_id),
        (leader_port, leader_id),
        calib_dir,
        drafts,
        force=args.force,
    )


def write_device_file(
    name: str,
    follower: tuple[str, str],
    leader: tuple[str, str],
    calib_dir: Path,
    drafts: list[CameraDraft],
    *,
    force: bool = False,
    mock: bool = False,
    scan: Callable[[], tuple[SerialPort, ...]] | None = None,
) -> Path:
    """Check, render and write one device file (and make it the default if there is none yet).

    The terminal and the panel's setup page both end here, so they accept and refuse the same
    things. Nothing is written when anything is wrong.
    """
    if not DEVICE_NAME_RE.fullmatch(name) or name.lower().endswith((".yaml", ".yml", ".rest")):
        # A name with a slash would be read as a path, and no command could find the device.
        raise SetupError(
            f"{name!r} is not a device name: use letters, digits, - and _ (no slash, no .yaml)"
        )
    path = paths.devices_dir() / f"{name}.yaml"
    if path.exists() and not force:
        raise SetupError(f"{path} exists; pass --force to overwrite or choose another --name")
    try:
        drafts = camerasetup.validate(list(drafts))
    except camerasetup.CameraSetupError as exc:
        raise SetupError(str(exc)) from exc
    serials = _validate_roles(follower[0], leader[0], (scan or _scan_ports)())
    text = render(name, follower, leader, str(calib_dir), drafts, serials, mock=mock)
    try:
        # Check it in memory first, so nothing is written (or replaced) when it is not valid.
        DeviceConfig.model_validate(yaml.safe_load(text))
    except Exception as exc:
        raise SetupError(f"the generated file is not valid: {exc}") from exc

    # Read the global settings before anything is written: a broken config.yaml must not leave a
    # replaced device file behind.
    config_file = paths.config_dir() / "config.yaml"
    current: dict = {}
    if config_file.is_file():
        try:
            loaded = yaml.safe_load(config_file.read_text(encoding="utf-8"))
        except (yaml.YAMLError, UnicodeError, OSError) as exc:
            raise SetupError(
                f"{config_file} cannot be read ({exc}); fix it, then run again"
            ) from exc
        if loaded is not None and not isinstance(loaded, dict):
            raise SetupError(f"{config_file} must hold a mapping; fix it, then run again")
        current = loaded or {}

    oscompat.atomic_write_text(path, text)
    if not current.get("default_device"):
        current["default_device"] = name
        oscompat.atomic_write_text(config_file, yaml.safe_dump(current, sort_keys=False))
        print(f"Default device: {name} ({config_file})")
    return path


ARM_KEYS = (("robot", "follower"), ("teleop", "leader"))


def update_device_file(
    name: str,
    follower: tuple[str, str],
    leader: tuple[str, str],
    calib_dir: Path,
    drafts: list[CameraDraft],
    *,
    scan: Callable[[], tuple[SerialPort, ...]] | None = None,
    now: datetime.datetime | None = None,
    mock: bool = False,
) -> tuple[Path, Path | None, list[str]]:
    """Change only what setup knows in an existing device file; keep everything else.

    The ports, USB serials and calibration ids of both arms, the calibration folder and (when
    ``drafts`` is not empty) the cameras are replaced. ``loop``, ``record``, ``datasets``,
    ``preview``, ``server`` and any other key stay as they are, and a camera that keeps its path
    keeps its own extra settings (``fourcc``). Comments are lost: the old file is copied to
    ``<name>.yaml.bak-<time>`` first. Returns ``(path, backup, changed keys)``; nothing is written
    (and ``backup`` is None) when nothing changes.
    """
    path = paths.devices_dir() / f"{name}.yaml"
    if not DEVICE_NAME_RE.fullmatch(name) or not path.is_file():
        raise SetupError(f"there is no device called {name!r} to update")
    try:
        old = yaml.safe_load(path.read_text(encoding="utf-8"))
        DeviceConfig.model_validate(old)
    except Exception as exc:
        raise SetupError(f"{path} is not a valid device file ({exc}); fix it first") from exc
    if any((old[key].get("type") == "mock") != mock for key, _ in ARM_KEYS):
        raise SetupError(
            f"{name!r} is a mock device; it has no ports to set up"
            if not mock
            else f"{name!r} is not a mock device"
        )
    try:
        drafts = camerasetup.validate(list(drafts))
    except camerasetup.CameraSetupError as exc:
        raise SetupError(str(exc)) from exc
    serials = _validate_roles(follower[0], leader[0], (scan or _scan_ports)())

    new = copy.deepcopy(old)
    for (key, _role), (port, calib_id), serial in zip(
        ARM_KEYS, (follower, leader), serials, strict=True
    ):
        arm = new[key]
        moved = serialports.port_key(str(arm.get("port", ""))) != serialports.port_key(port)
        arm["port"], arm["id"] = port, calib_id
        if serial:
            arm["usb_serial"] = serial
        elif moved:
            arm.pop("usb_serial", None)  # a serial of the old port would refuse the new one
    # Keep the device's own calibration folder when it holds both chosen files; point it at the
    # folder setup read from only when it does not (else Connect would find no file).
    old_dir = new.get("calibration_dir")
    kept = old_dir is not None and all(
        (Path(str(old_dir)).expanduser() / kind / sub / f"{calib_id}.json").is_file()
        for (kind, sub), (_port, calib_id) in zip(
            (("robots", "so_follower"), ("teleoperators", "so_leader")),
            (follower, leader),
            strict=True,
        )
    )
    if not kept and (
        old_dir is None or Path(str(old_dir)).expanduser() != Path(calib_dir).expanduser()
    ):
        new["calibration_dir"] = str(calib_dir)
    if drafts:
        cameras: dict[str, dict] = {}
        previous = {
            camerasetup.path_key(str(c.get("path", ""))): c
            for c in (new.get("cameras") or {}).values()
            if isinstance(c, dict)
        }
        for d in drafts:
            base = dict(previous.get(camerasetup.path_key(d.path), {}))
            base.update(
                type="mock" if mock else "opencv",
                path=d.path,
                width=d.width,
                height=d.height,
                fps=d.fps,
            )
            if d.fourcc:  # measured with this format: it is what makes the mode work
                base["fourcc"] = d.fourcc
            cameras[d.name] = base
        new["cameras"] = cameras

    changed = _changed_keys(old, new)
    if not changed:
        return path, None, []
    try:
        DeviceConfig.model_validate(new)
    except Exception as exc:
        raise SetupError(f"the updated file would not be valid: {exc}") from exc
    stamp = (now or datetime.datetime.now()).strftime("%Y%m%d-%H%M%S")
    backup = path.with_name(f"{path.name}.bak-{stamp}")
    shutil.copy2(path, backup)
    header = (
        f"# Updated by `armlab setup` ({stamp}): ports, calibration ids and cameras.\n"
        f"# The previous version, with its comments, is {backup.name}.\n"
    )
    oscompat.atomic_write_text(
        path, header + yaml.safe_dump(new, sort_keys=False, allow_unicode=True)
    )
    try:
        from armlab.config import load_device

        load_device(path)
    except Exception as exc:  # never leave a device that does not load
        shutil.copy2(backup, path)
        raise SetupError(f"the updated file did not load ({exc}); the old one is back") from exc
    return path, backup, changed


def _changed_keys(old, new, prefix: str = "") -> list[str]:
    """Dotted keys whose value differs (``robot.port``, ``cameras.front.fps``)."""
    if isinstance(old, dict) and isinstance(new, dict):
        out: list[str] = []
        for key in list(old) + [k for k in new if k not in old]:
            out += _changed_keys(old.get(key), new.get(key), f"{prefix}{key}.")
        return out
    return [] if old == new else [prefix.rstrip(".")]
