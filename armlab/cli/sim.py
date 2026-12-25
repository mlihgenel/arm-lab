"""``armlab sim generate``: simulated episodes of the scripted expert, made as a background job."""

from __future__ import annotations

import argparse
import contextlib
import sys
import time
from pathlib import Path

POLL_S = 0.5
MAX_EPISODES = 500
RECORDING = ("RECORDING", "RESETTING", "SAVING")


def _whole(low: int, high: int):
    def number(text: str) -> int:
        value = int(text)
        if not low <= value <= high:
            raise argparse.ArgumentTypeError(f"must be from {low} to {high}")
        return value

    return number


def add_arguments(p: argparse.ArgumentParser) -> None:
    sub = p.add_subparsers(dest="action", metavar="<action>", required=True)
    s = sub.add_parser("generate", help="make a new dataset with the scripted expert")
    s.add_argument("--device", help="device whose camera, rates and dataset folder are used")
    s.add_argument("--name", required=True, help="the new dataset")
    s.add_argument("--episodes", type=_whole(1, MAX_EPISODES), required=True, help="how many")
    s.add_argument(
        "--seed", type=_whole(0, 2**31 - 1), default=0, help="the same seed makes the same episodes"
    )
    # written out here: the simulator's modules are imported only when they are needed
    s.add_argument(
        "--scene",
        choices=("pencil", "cube"),
        default="pencil",
        help="what is on the table (default: pencil)",
    )
    s.add_argument(
        "--variation",
        choices=("place", "look", "all"),
        default="all",
        help="what differs: only places and speeds; also camera, light and colours; also friction "
        "and mass (default)",
    )
    s.add_argument(
        "--gripper-turn",
        type=int,
        choices=(0, 90, 180, 270),
        help="degrees; default: as saved on the Operate page",
    )
    s.add_argument("--task", help="the task text of the episodes")


def _agent_problem(port: int) -> str | None:
    """Why nothing may start now: the arm's control loop comes first."""
    from armlab.cli import daemon

    status = daemon.status_json(port)
    if status is None:
        return "the agent is not responding" if daemon._read_pid() else None
    state = status.get("state")
    if state in RECORDING or (status.get("job") or {}).get("dataset"):
        return "finish the recording first"
    if state == "POLICY":
        return "stop the running model first"
    return "disconnect the arm first" if state not in (None, "DISCONNECTED") else None


def run(args: argparse.Namespace) -> int:
    from pydantic import ValidationError

    from armlab import config, dataset_import, paths, recording
    from armlab.cli import daemon
    from armlab.hw import lerobot_compat
    from armlab.jobs import DatasetBusy, Store, lock_dataset, sim_generate
    from armlab.jobs.manager import JobManager, Refused

    if not config.sim_available():
        return _error(config.SIM_INSTALL)
    if problem := lerobot_compat.problem(lerobot_compat.installed_version()):
        return _error(problem)
    from armlab.sim import settings

    try:
        if not recording.NAME_RE.fullmatch(args.name):
            raise ValueError("Invalid dataset name.")
        entry = paths.resolve_device(args.device)
        device = config.selected_device(entry.path, sim=True)
        if not device.cameras:
            raise ValueError("the device has no camera")
        if not any(c.path == "sim://gripper" for c in device.cameras.values()):
            raise ValueError("generating needs the camera on the gripper (path sim://gripper)")
        if device.loop.record_hz != 30 or device.loop.teleop_hz != 60:
            raise ValueError("generating needs loop.teleop_hz 60 and loop.record_hz 30")
        info = daemon._read_pid()
        port = int(info["port"]) if info else device.server.port
        if problem := _agent_problem(port):
            raise ValueError(problem)
        root = Path(device.datasets.write_root).expanduser().resolve()
        sizes = [(camera.width, camera.height) for camera in device.cameras.values()]
        total = args.episodes * sim_generate.EPISODE_BYTES * len(sizes)
        need = recording.episode_bytes(sizes, 30, sim_generate.LONGEST_S)
        free = recording.free_bytes(root)
        text = f"about {total / 1e6:.0f} MB for {args.episodes} episodes"
        if free is not None and free < total:
            raise ValueError(f"not enough disk space: {text}, {free / 1e6:.0f} MB free")
        if short := recording.disk_shortfall(root, need):
            raise ValueError(short)
        with lock_dataset(root / args.name):
            sim_generate.clear_leftover(root / args.name)
            dataset_import.check_target(root, args.name)
    except (DatasetBusy, LookupError, OSError, ValidationError, ValueError) as exc:
        return _error(exc)

    turn, saved = args.gripper_turn, paths.sim_settings_file(entry)
    if turn is not None:
        print(f"gripper turn: {turn} degrees")
    else:
        turn = settings.load(saved)["gripper_turn"]
        if saved.is_file():
            print(f"gripper turn: {turn} degrees (saved on the Operate page)")
        else:
            print(f"no saved gripper turn: using {turn} degrees (--gripper-turn changes it)")
    print(f"{root / args.name}: {text}")
    params = {
        "name": args.name,
        "write_root": str(root),
        "device": device.name,
        "scene": args.scene,
        "variation": args.variation,
        "gripper_turn": turn,
        "episodes": args.episodes,
        "seed": args.seed,
        "task": args.task or sim_generate.TASKS[args.scene],
        "fps": 30,
        "robot": device.robot.model_dump(mode="json"),
        "cameras": {n: c.model_dump(mode="json") for n, c in device.cameras.items()},
        "record": device.record.model_dump(mode="json"),
        "joint_margin_deg": config.SafetyConfig().joint_margin_deg,
        "port": port,
    }

    def busy(states: tuple[str, ...]) -> bool:
        status = daemon.status_json(port, timeout=1.0) or {}
        return status.get("state") in states

    manager = JobManager(
        Store(),
        recording=lambda: "the recording" if busy(RECORDING) else None,
        model_running=lambda: busy(("POLICY",)),
    )
    try:
        record = manager.submit("sim_generate", args.name, params)
    except Refused as exc:
        return _error(exc)
    print(f"job {record['id']}; Ctrl-C stops it and keeps the saved episodes", flush=True)
    return _follow(manager, record["id"])


def _follow(manager, job_id: str) -> int:
    """Show the job until it ends. It goes on by itself if this command is killed."""
    from armlab.jobs import ACTIVE

    said = None
    while True:
        try:
            record = manager.store.get(job_id)
            if record["state"] not in ACTIVE:
                break
            waiting = "waiting for another job" if record["pid"] is None else "starting"
            line = record["phase"] or waiting
            if line != said:
                print(line, flush=True)
                said = line
            time.sleep(POLL_S)
            manager.poll()
        except KeyboardInterrupt:
            print("stopping...", flush=True)
            with contextlib.suppress(Exception):  # it may have ended just now
                manager.cancel(job_id)
    text = record.get("message") or record["state"]
    if record["state"] == "done":
        print(text)
        return 0
    print(text if record["state"] != "cancelled" else f"Cancelled. {text}", file=sys.stderr)
    return 1


def _error(why: object) -> int:
    print(f"error: {why}", file=sys.stderr)
    return 2
