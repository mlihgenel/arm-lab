"""Make a dataset of simulated episodes (``armlab sim generate`` and the Scenes page).

In a built-in scene the scripted expert moves the arm; in one of the user, a way that was looked
for in the physics of every episode (``armlab.sim.pickplace``).

The dataset is written like a recording: every saved episode is on the disk before the next one
begins, and until it is closed its record says ``in_progress``. So it keeps its episodes when the
job is cancelled or the disk fills up, and after a crash it is listed as incomplete, for
``armlab dataset repair``.
"""

from __future__ import annotations

import contextlib
import logging
import math
import shutil
import threading
import time
from collections import Counter
from pathlib import Path
from typing import Any

from armlab import __version__, dataset_import, recording
from armlab.config import ArmConfig, CameraConfig, DeviceConfig, RecordConfig, SafetyConfig
from armlab.hw import lerobot_compat
from armlab.hw.base import JOINTS
from armlab.jobs import Stopped, lock_dataset
from armlab.sim import scenebuild, scenefile
from armlab.sim.scene import EXAM_FROM, GRIPPER_TURNS
from armlab.sim.scenebuild import Area
from armlab.sim.scenefile import SceneFile

log = logging.getLogger(__name__)

MAX_EPISODES = 500
TRIES = 3  # at most, per wanted episode
HOPELESS = 20  # tries in a row without an episode: nor will the next ones have one
LOOK_S = 1.0  # how often the job looks whether an arm was connected
WAIT_S = 2.0
EPISODE_BYTES = 1_500_000  # a finished 640x480 episode takes about 1 MB
LONGEST_S = 25.0
TIMED = 3  # episodes before the time left is estimated
GATES = {
    "plan": "no way to grasp it",
    "task": "not in its container at the end",
    "motion": "motion check",
    "physics": "impossible physics",
    "unseen": "not seen by the gripper camera at the start",
    "picture": "picture check",
    "copy": "same motion twice",
}
TASKS = {"pencil": "put the pencil in the holder", "cube": "put the cube in the bin"}
CONNECTED = "waiting: an arm is connected"


def most_tries(episodes: int) -> int:
    """With a few episodes, bad luck alone would end the job."""
    return max(HOPELESS, TRIES * episodes)


def arm_connected(port: int) -> bool:
    """Whether a running agent has an arm, real or simulated. One that does not answer may."""
    from armlab.cli import daemon

    info = daemon._read_pid()
    status = daemon.status_json(int(info["port"]) if info else port, timeout=1.0)
    if status is None:
        return info is not None
    return status.get("state") not in (None, "DISCONNECTED")


def unavailable() -> str | None:
    """What has to be installed first."""
    from armlab import config
    from armlab.hw import lerobot_compat

    if not config.sim_available():
        return config.SIM_INSTALL
    return lerobot_compat.problem(lerobot_compat.installed_version())


def request(
    device: DeviceConfig,
    *,
    name: str,
    scene: str,
    file: SceneFile | None,
    episodes: int,
    variation: str,
    seed: int,
    gripper_turn: int,
    port: int,
    task: str | None = None,
    area: Area | None = None,
) -> dict[str, Any]:
    """What the job needs to know, with the scene as it is now. ``ValueError`` or another one with
    a sentence for the user: it cannot be made. ``file``: None for a built-in scene."""
    if not recording.NAME_RE.fullmatch(name):
        raise ValueError("Invalid dataset name.")
    if not 1 <= episodes <= MAX_EPISODES:
        raise ValueError(f"The number of episodes must be from 1 to {MAX_EPISODES}.")
    highest = EXAM_FROM - most_tries(episodes)
    if not 0 <= seed <= highest:
        raise ValueError(f"The seed must be from 0 to {highest}.")
    if variation not in scenebuild.VARIATIONS:
        raise ValueError(f"The variation must be one of {', '.join(scenebuild.VARIATIONS)}.")
    if gripper_turn not in GRIPPER_TURNS:
        raise ValueError(f"The gripper turn must be one of {GRIPPER_TURNS}.")
    if area is not None:
        scenebuild.check_area(area, file)
    if file is None:
        task = task or TASKS[scene]
    elif task not in (None, file.task.text):
        raise ValueError(f'the scene says what the task is: "{file.task.text}"')
    else:
        task = file.task.text
    if not device.cameras:
        raise ValueError("the device has no camera")
    if not any(c.path == "sim://gripper" for c in device.cameras.values()):
        raise ValueError("generating needs the camera on the gripper (path sim://gripper)")
    if device.loop.record_hz != 30 or device.loop.teleop_hz != 60:
        raise ValueError("generating needs loop.teleop_hz 60 and loop.record_hz 30")
    root = Path(device.datasets.write_root).expanduser().resolve()
    sizes = [(camera.width, camera.height) for camera in device.cameras.values()]
    total = room_for(episodes, len(sizes))
    free = recording.free_bytes(root)
    if free is not None and free < total:
        raise ValueError(
            f"not enough disk space: about {total / 1e6:.0f} MB for {episodes} episodes, "
            f"{free / 1e6:.0f} MB free"
        )
    if short := recording.disk_shortfall(root, recording.episode_bytes(sizes, 30, LONGEST_S)):
        raise ValueError(short)
    with lock_dataset(root / name):
        clear_leftover(root / name)
        dataset_import.check_target(root, name)
    return {
        "name": name,
        "write_root": str(root),
        "device": device.name,
        "scene": scene,
        "file": None if file is None else scenefile.content(file),
        "area": None if area is None else {"x": list(area.x), "y": list(area.y)},
        "variation": variation,
        "gripper_turn": gripper_turn,
        "episodes": episodes,
        "seed": seed,
        "task": task,
        "fps": 30,
        "robot": device.robot.model_dump(mode="json"),
        "cameras": {n: c.model_dump(mode="json") for n, c in device.cameras.items()},
        "record": device.record.model_dump(mode="json"),
        "joint_margin_deg": SafetyConfig().joint_margin_deg,
        "port": port,
    }


def room_for(episodes: int, cameras: int) -> int:
    """About how many bytes they take."""
    return episodes * EPISODE_BYTES * cameras


def clear_leftover(path: Path) -> None:
    """Remove what a killed run left before its first episode was saved. Anything that is not
    certainly that stays. Hold the dataset's name."""
    side = recording.read_sidecar(path) if path.is_dir() and not path.is_symlink() else {}
    if (
        "generated" in side
        and side.get("recording_status") == "in_progress"
        and side.get("episodes_saved") == 0
        and recording.episodes_in(path) == 0
    ):
        shutil.rmtree(path, ignore_errors=True)


def open_dataset(params: dict, path: Path) -> recording.DatasetBackend:
    """The writer of a real SO-101's recordings, for the simulated arm."""
    from armlab.hw.sim import SimArm

    cameras = {name: CameraConfig(**c) for name, c in params["cameras"].items()}
    robot = SimArm(ArmConfig(**params["robot"]), cameras=cameras).dev
    make = recording.lerobot_dataset_factory(robot, RecordConfig(**params["record"]))
    return make(path, f"local/{path.name}", params["task"], params["fps"])


class _Dataset:
    """The dataset being made. Its folder appears with the first motion worth drawing."""

    def __init__(self, params: dict, path: Path, sidecar: dict[str, Any]) -> None:
        self._params, self.path, self.sidecar = params, path, sidecar
        self._ds: recording.DatasetBackend | None = None
        self._broken = False
        self._pending: dict[str, Any] | None = None
        self.saved = 0

    def _write(self, status: str) -> None:
        self.sidecar |= {"recording_status": status, "episodes_saved": self.saved}
        recording.write_sidecar(self.path, self.sidecar)

    def add(self, pictures: dict[str, Any], state, action) -> None:
        if self._ds is None:
            self._ds = open_dataset(self._params, self.path)
            self._write("in_progress")
        joints = {f"{j}.pos": float(v) for j, v in zip(JOINTS, state, strict=True)}
        self._ds.add_frame(
            {**joints, **pictures}, {j: float(v) for j, v in zip(JOINTS, action, strict=True)}
        )

    def discard(self) -> None:
        if self._ds is not None:
            self._ds.discard_episode()

    def save(self, row: dict[str, Any]) -> None:
        assert self._ds is not None
        self._pending = {"index": self.saved, **row}
        self._broken = True  # until it is certain that the episode is there
        self._ds.save_episode()
        self._broken = False
        self.sidecar["episodes"].append(self._pending)
        self._pending = None
        self.saved += 1
        self._write("in_progress")

    def close(self) -> str | None:
        """Leave a valid dataset with the saved episodes, or none. Returns what is wrong."""
        if self._ds is None:
            return None
        ds, status = self._ds, "complete"
        try:
            ds.close()
        except Exception:  # noqa: BLE001 - repaired below
            log.exception("could not close %s", self.path)
            self._broken = True
        if not self.saved and not self._broken:
            shutil.rmtree(self.path, ignore_errors=True)  # an empty dataset is of no use
            return None
        if self._broken:
            kept = None
            with contextlib.suppress(Exception):
                kept = ds.recover()
            if kept is None and not self.saved:
                shutil.rmtree(self.path, ignore_errors=True)
                return None
            status = "incomplete" if kept is None else "repaired"
            if kept is not None:
                if self._pending is not None and kept == self.saved + 1:
                    self.sidecar["episodes"].append(self._pending)
                self._pending = None
                self.saved = kept
                self.sidecar["episodes"] = self.sidecar["episodes"][:kept]
        self._write(status)
        if status == "incomplete":
            return "run `armlab dataset repair`"
        problems = ds.validate()
        return problems[0] if problems else None


def _left(seconds: float) -> str:
    minutes = math.ceil(seconds / 60)
    if minutes < 60:
        return f"about {minutes} min left"
    return f"about {minutes // 60} h {minutes % 60} min left"


def _refusals(refused: Counter) -> str:
    return ", ".join(f"{GATES[gate]} {n}" for gate, n in refused.most_common())


def _summary(saved: int, wanted: int, tries: int, refused: Counter) -> str:
    """For example: 57 of 60 episodes, 79 tries, 72% kept (no way to grasp it 2)"""
    text = f"{saved} of {wanted} episodes"
    if tries:
        text += f", {tries} {'try' if tries == 1 else 'tries'}, {round(100 * saved / tries)}% kept"
    return text + (f" (not kept: {_refusals(refused)})" if refused else "")


def _sidecar(params: dict) -> dict[str, Any]:
    import mujoco

    name, file = params["scene"], _file(params)
    scene_id = scenebuild.setup(name, file).scene_id()
    side = recording.new_sidecar(
        params["task"],
        params["device"],
        {"follower": scene_id},
        {"agent": __version__, "lerobot": lerobot_compat.installed_version()},
        source="sim",
        sim={
            "scene": name,
            "scene_id": scene_id,
            "mujoco": mujoco.__version__,
            "gripper_turn": params["gripper_turn"],
            "method": "scripted" if file is None else "planned",
            "variation": params["variation"],
            **({} if file is None else {"file": params["file"]}),
        },
    )
    area = {"area": params["area"]} if params.get("area") else {}
    return {**side, "generated": {"seed": params["seed"], **area}, "episodes": []}


def _file(params: dict) -> SceneFile | None:
    content = params.get("file")
    return None if content is None else scenefile.validate(content)


def run(params: dict, ctx) -> dict:
    from armlab.sim.generate import CAMERA, Generator, Rejected

    root, name = Path(params["write_root"]).expanduser().resolve(), params["name"]
    clear_leftover(root / name)
    dataset_import.check_target(root, name)
    root.mkdir(parents=True, exist_ok=True)
    wanted = params["episodes"]
    sizes = {name: (c["width"], c["height"]) for name, c in params["cameras"].items()}
    file, area = _file(params), params.get("area")
    sources = scenebuild.setup(params["scene"], file).cameras
    views = {name: sources[c["path"]] for name, c in params["cameras"].items()}
    on_gripper = next(name for name, view in views.items() if view == CAMERA)
    others = [name for name in views if name != on_gripper]
    cancelled: threading.Event = ctx.stop_when_asked()
    refused: Counter = Counter()
    dataset = _Dataset(params, root / name, _sidecar(params))
    tries, in_vain, phase, looked = 0, 0, "starting", -math.inf

    def progress(text: str) -> None:
        ctx.progress(dataset.saved / wanted, text)

    def between() -> None:
        """Stop when asked; make room for the control loop while an arm is connected."""
        nonlocal looked
        if cancelled.is_set():
            raise Stopped("cancelled")
        if time.monotonic() - looked < LOOK_S:
            return
        while arm_connected(params["port"]):
            progress(CONNECTED)
            if cancelled.wait(WAIT_S):
                raise Stopped("cancelled")
        looked = time.monotonic()
        progress(phase)

    maker = Generator(
        scene=params["scene"],
        variation=params["variation"],
        file=file,
        area=None if area is None else Area(tuple(area["x"]), tuple(area["y"])),
        gripper_turn=params["gripper_turn"],
        size=sizes[on_gripper],
        other_sizes=[sizes[name] for name in others],
        max_relative_target=params["robot"]["max_relative_target"],
        joint_margin_deg=params["joint_margin_deg"],
        between=between,
    )
    state, why, worked = "done", None, 0.0
    try:
        while dataset.saved < wanted and tries < most_tries(wanted):
            phase = _summary(dataset.saved, wanted, tries, refused)
            if dataset.saved >= TIMED:
                phase += ", " + _left(worked / dataset.saved * (wanted - dataset.saved))
            between()
            began = time.monotonic()
            seed = params["seed"] + tries
            tries += 1
            try:
                take = maker.take(seed)
                seconds = len(take.actions) / params["fps"]
                need = recording.episode_bytes(list(sizes.values()), params["fps"], seconds)
                if short := recording.disk_shortfall(root, need):
                    raise Stopped("failed", short)
                for picture, pose, at, sent in zip(
                    maker.pictures(take), take.poses, take.states, take.actions, strict=True
                ):
                    pictures = {on_gripper: picture}
                    for name in others:
                        pictures[name] = maker.draw(pose, camera=views[name], size=sizes[name])
                    dataset.add(pictures, at, sent)
            except Rejected as exc:
                refused[exc.gate] += 1
                in_vain += 1
                last = str(exc)
                dataset.discard()
                ctx.log(f"seed {seed}: not kept ({exc.gate}): {exc}")
            else:
                dataset.save(_row(take, params["fps"]))
                maker.keep(take)
                in_vain = 0
                ctx.log(f"seed {seed}: episode {dataset.saved}, {len(take.actions)} frames")
            worked += time.monotonic() - began
            if in_vain == HOPELESS:
                raise Stopped("failed", f"Not finished: {HOPELESS} tries in a row failed. {last}")
        if dataset.saved < wanted:
            state, why = "failed", "Not finished: too many tries were not usable."
    except Stopped as exc:
        state, why = exc.state, str(exc) or None
    except Exception as exc:  # noqa: BLE001 - what was saved is kept whatever happened
        log.exception("generating stopped")
        state, why = "failed", f"{exc or type(exc).__name__}"
        if isinstance(exc, OSError):
            why = f"Could not write the dataset: {exc.strerror or exc}"
    finally:
        maker.close()
    dataset.sidecar["generated"] |= {"tries": tries, "refused": dict(refused)}
    ctx.progress(dataset.saved / wanted, "checking the result")
    if problem := dataset.close():
        state, why = "failed", " ".join(filter(None, (why, f"Check the dataset: {problem}")))
    text = " ".join(filter(None, (why, _summary(dataset.saved, wanted, tries, refused))))
    result = {
        "name": name,
        "episodes": dataset.saved,
        "tries": tries,
        "refused": dict(refused),
        "message": text,
    }
    ctx.log(text)
    if state != "done":
        raise Stopped(state, text, result)
    return result


def _row(take, fps: int) -> dict[str, Any]:
    """An episode's record: like a recorded one's, with what made it."""
    return {
        "frames": len(take.actions),
        "wall_s": round(len(take.actions) / fps, 2),
        "dup_frames": 0,
        "timing_ok": True,  # simulated time does not depend on how fast the computer was
        "source": "sim",
        "sim": {
            "seed": take.place,
            "success": True,
            "episode_seed": take.seed,
            "start_at": list(take.start_at),  # where the target lay, in metres on the table
            "variation": take.values,
        },
    }
