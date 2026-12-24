"""Make a dataset of simulated episodes with the scripted expert (``armlab sim generate``).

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
from armlab.config import ArmConfig, CameraConfig, RecordConfig
from armlab.hw import lerobot_compat
from armlab.hw.base import JOINTS
from armlab.jobs import Stopped

log = logging.getLogger(__name__)

TRIES = 3  # at most, per wanted episode
LOOK_S = 1.0  # how often the job looks whether an arm was connected
WAIT_S = 2.0
EPISODE_BYTES = 1_500_000  # a finished 640x480 episode takes about 1 MB
LONGEST_S = 20.0
TIMED = 3  # episodes before the time left is estimated
GATES = {
    "plan": "no way to grasp it",
    "task": "not in its container at the end",
    "motion": "motion check",
    "physics": "impossible physics",
    "picture": "picture check",
    "copy": "same motion twice",
}
TASKS = {"pencil": "put the pencil in the holder", "cube": "put the cube in the bin"}
CONNECTED = "waiting: an arm is connected"


def arm_connected(port: int) -> bool:
    """Whether a running agent has an arm, real or simulated. One that does not answer may."""
    from armlab.cli import daemon

    info = daemon._read_pid()
    status = daemon.status_json(int(info["port"]) if info else port, timeout=1.0)
    if status is None:
        return info is not None
    return status.get("state") not in (None, "DISCONNECTED")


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
        self._broken = True  # until it is certain that the episode is there
        self._ds.save_episode()
        self._broken = False
        self.sidecar["episodes"].append({"index": self.saved, **row})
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

    from armlab.sim import scene

    name = params["scene"]
    scene_id = scene.compute_scene_id(scene=name)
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
            "method": "scripted",
            "variation": params["variation"],
        },
    )
    return {**side, "generated": {"seed": params["seed"]}, "episodes": []}


def run(params: dict, ctx) -> dict:
    from armlab.sim import scene
    from armlab.sim.generate import CAMERA, Generator, Rejected

    root, name = Path(params["write_root"]).expanduser().resolve(), params["name"]
    clear_leftover(root / name)
    dataset_import.check_target(root, name)
    root.mkdir(parents=True, exist_ok=True)
    wanted = params["episodes"]
    sizes = {name: (c["width"], c["height"]) for name, c in params["cameras"].items()}
    views = {name: scene.RECORDED_CAMERAS[c["path"]] for name, c in params["cameras"].items()}
    on_gripper = next(name for name, view in views.items() if view == CAMERA)
    others = [name for name in views if name != on_gripper]
    cancelled: threading.Event = ctx.stop_when_asked()
    refused: Counter = Counter()
    dataset = _Dataset(params, root / name, _sidecar(params))
    tries, phase, looked = 0, "starting", -math.inf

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
        gripper_turn=params["gripper_turn"],
        size=sizes[on_gripper],
        other_sizes=[sizes[name] for name in others],
        max_relative_target=params["robot"]["max_relative_target"],
        joint_margin_deg=params["joint_margin_deg"],
        between=between,
    )
    state, why, worked = "done", None, 0.0
    try:
        while dataset.saved < wanted and tries < TRIES * wanted:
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
                dataset.discard()
                ctx.log(f"seed {seed}: not kept ({exc.gate}): {exc}")
            else:
                dataset.save(_row(take, params["fps"]))
                maker.keep(take)
                ctx.log(f"seed {seed}: episode {dataset.saved}, {len(take.actions)} frames")
            worked += time.monotonic() - began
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
            "variation": take.values,
        },
    }
