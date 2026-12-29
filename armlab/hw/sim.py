"""Simulated follower arm and cameras backed by an isolated subprocess.

No worker call ever blocks on the pipe: a writer thread sends only the latest goal (or control
command) and periodic heartbeats, while a reader thread keeps the newest joint state and frames.
If the subprocess dies, goes silent for 200 ms, or sends a corrupt message, every subsequent call
raises :class:`SimLost` (no fake positions, no silent restart).
"""

from __future__ import annotations

import contextlib
import logging
import math
import os
import random
import subprocess
import tempfile
import threading
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from armlab import oscompat
from armlab.config import ArmConfig, CameraConfig
from armlab.hw import lerobot_compat
from armlab.hw.base import (
    JOINTS,
    OBS_MAX_FRAME_AGE_MS,
    CalibrationInfo,
    CameraFrameError,
    Health,
    Positions,
)
from armlab.sim import protocol, scene, scenefile, units
from armlab.sim.scenestore import SceneNotFound, SceneStore

log = logging.getLogger("armlab.sim")

STATE_TIMEOUT_S = 1.0
START_TIMEOUT_S = 10.0
CLOSE_TIMEOUT_S = 2.0
PING_INTERVAL_S = 0.05
OVERVIEW_WATCHED_S = 1.0  # somebody looks at it when it was read this recently


class SimLost(ConnectionError):
    """The simulation subprocess died, timed out, or sent an invalid message."""


class SceneUnusable(SimLost):
    """The chosen scene is gone or its file is broken: no simulation was started."""


class SimCamera:
    """One camera stream coming from the simulation subprocess."""

    def __init__(self, cfg: CameraConfig, arm: SimArm, name: str) -> None:
        self.cfg = cfg
        self._arm = arm
        self._name = name
        self.connected = False

    def connect(self) -> None:
        self.connected = True

    def disconnect(self) -> None:
        self.connected = False

    def latest_timestamp(self) -> float | None:
        if not self.connected:
            return None
        return self._arm._camera_timestamp(self._name)

    def read_latest(self, max_age_ms: float) -> tuple[np.ndarray, float]:
        if not self.connected:
            raise TimeoutError("camera not connected")
        frame, ts = self._arm._camera_frame(self._name)
        if frame is None or ts is None:
            raise TimeoutError("no frame received yet")
        if (time.perf_counter() - ts) * 1000.0 > max_age_ms:
            raise TimeoutError(f"no frame newer than {max_age_ms:g} ms")
        return frame, ts


@dataclass(frozen=True)
class SimRobot:
    """What LeRobot's dataset writer reads of a robot, equal to a real SO-101 follower's."""

    name: str
    action_features: dict[str, type]
    observation_features: dict[str, type | tuple[int, int, int]]
    cameras: dict[str, CameraConfig]


class SimArm:
    """Client for the simulation subprocess satisfying :class:`armlab.hw.base.ArmBackend`."""

    role = "follower"

    def __init__(
        self,
        cfg: ArmConfig,
        *,
        command: list[str] | None = None,
        cameras: dict[str, CameraConfig] | None = None,
        state_timeout_s: float = STATE_TIMEOUT_S,
        start_timeout_s: float = START_TIMEOUT_S,
        close_timeout_s: float = CLOSE_TIMEOUT_S,
        ping_interval_s: float = PING_INTERVAL_S,
    ) -> None:
        self.cfg = cfg
        self._camera_cfgs: dict[str, CameraConfig] = dict(cameras or {})
        self._custom_command = command is not None
        if command is not None:
            self._command = list(command)
        else:
            self._command = [*oscompat.module_command("armlab.sim.server")]
            for cam_name, cam_cfg in self._camera_cfgs.items():
                self._command += [
                    "--camera",
                    f"{cam_name}:{cam_cfg.path}:{cam_cfg.width}x{cam_cfg.height}@{cam_cfg.fps}",
                ]
        self._state_timeout_s = state_timeout_s
        self._start_timeout_s = start_timeout_s
        self._close_timeout_s = close_timeout_s
        self._ping_interval_s = ping_interval_s

        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._proc: subprocess.Popen[bytes] | None = None
        self._threads: list[threading.Thread] = []
        self._log_thread: threading.Thread | None = None
        self._overview_angle = scene.DEFAULT_OVERVIEW_ANGLE
        self.gripper_turn = 0  # degrees, see scene.GRIPPER_TURNS
        self.scene_name = scene.DEFAULT_SCENE  # see scene.SCENES
        # The user's scene as it was read when it was chosen or, later, when the arm connected:
        # the file can change while the simulation runs. None for a built-in scene.
        self.scene_file: scenefile.SceneFile | None = None
        self.scene_trying = False
        self._scene_snapshot = False  # reconnect once using the previous in-memory saved version

        self._connected = False
        self._ready = False
        self._has_state = False
        self._closing = False
        self._lost: str | None = None
        self._scene_id = "sim"
        self._scene_seed: int | None = None
        self._scene_resets = 0
        self._scene_success: bool | None = None
        self._scene_seq = 0  # the reset command the cube's place comes from
        self._reset_seq = 0  # the newest reset command
        self._mujoco: str | None = None
        self._clock: tuple[float, float] | None = None
        self._limits_rad: dict[str, tuple[float, float]] = dict(units.DEFAULT_LIMITS_RAD)
        self._stderr_tail: deque[str] = deque(maxlen=20)
        self._stderr_logged = False

        self._seq = 0
        self._acked_seq = 0
        self._unacked: list[tuple[int, float]] = []
        self._pending_goal: tuple[int, dict[str, float]] | None = None
        self._pending_ctrls: list[dict[str, Any]] = []
        self._goal_rad: dict[str, float] = {j: 0.0 for j in JOINTS}

        self._last_qpos: dict[str, float] = {j: 0.0 for j in JOINTS}
        self._objects: dict[str, list[float]] = {}  # name -> x y z and w x y z, with _last_qpos
        self._overview_read_at = -math.inf
        self._last_state_at = 0.0
        self._frames: dict[str, tuple[np.ndarray, float, int]] = {}  # name -> (rgb, ts, stamp)
        self._frame_scenes: dict[str, int] = {}  # name -> cube resets when it was drawn
        self._last_observed_stamps: dict[str, int] = {}
        self.dup_frames = 0

        self.overview = SimCamera(
            CameraConfig(type="sim", path="sim://overview", width=640, height=480, fps=30),
            self,
            "overview",
        )
        self.camera: tuple[str, SimCamera] | None = None
        self.extra_cameras: dict[str, SimCamera] = {}
        for i, (cam_name, cam_cfg) in enumerate(self._camera_cfgs.items()):
            cam = SimCamera(cam_cfg, self, cam_name)
            if i == 0:
                self.camera = (cam_name, cam)
            else:
                self.extra_cameras[cam_name] = cam

    @property
    def last_sent_seq(self) -> int:
        with self._lock:
            return self._seq

    @property
    def last_acked_seq(self) -> int:
        with self._lock:
            return self._acked_seq

    @property
    def scene_seed(self) -> int | None:
        """Seed of the cube's current place; None if the process does not tell."""
        with self._lock:
            return self._scene_seed

    @property
    def scene_resets(self) -> int:
        """How many times the cube was put in a new place since connecting."""
        with self._lock:
            return self._scene_resets

    @property
    def scene_success(self) -> bool | None:
        """The cube lies in the bin, let go and still; None if the process does not tell."""
        with self._lock:
            return self._scene_success

    @property
    def scene_ready(self) -> bool:
        """The newest reset is done, and every recording camera's newest picture shows it."""
        with self._lock:
            return self._scene_seq >= self._reset_seq and all(
                self._frame_scenes.get(name) == self._scene_resets for name in self._camera_cfgs
            )

    @property
    def clock(self) -> tuple[float, float] | None:
        """Simulated time and the process's wall time it belongs to, in seconds."""
        with self._lock:
            return self._clock

    def scene_info(self) -> dict[str, Any]:
        """What a dataset must keep to say in which simulation it was recorded."""
        with self._lock:
            info = {
                "scene": self.scene_name,
                "scene_id": self._scene_id,
                "mujoco": self._mujoco,
                "gripper_turn": self.gripper_turn,
            }
            if self.scene_file is not None:
                info["file"] = scenefile.content(self.scene_file)
            return info

    @property
    def scene_revision(self) -> str | None:
        file = self.scene_file
        return None if file is None else scenefile.revision(file)

    @property
    def scene_check_failed(self) -> str | None:
        """Why the task of the user's scene cannot be done, if a check of this version said so."""
        revision = self.scene_revision
        kept = None if revision is None else SceneStore().kept_check(revision)
        if kept is None or kept["ok"]:
            return None
        why = next((p.get("message") for p in kept["problems"] if p.get("blocking")), None)
        return f"This scene does not pass its check. {why or ''}".rstrip()

    @property
    def scene_objects(self) -> tuple[str, str]:
        """What is picked up and what it is put in, as messages call them."""
        file = self.scene_file
        return scene.objects(self.scene_name) if file is None else (file.task.put, file.task.into)

    @property
    def dev(self) -> SimRobot:
        """The robot a dataset describes: the installed LeRobot's SO-101, without its arm."""
        if problem := lerobot_compat.problem(lerobot_compat.installed_version()):
            raise RuntimeError(f"{problem} (see docs/install.md)")
        from lerobot.robots.so_follower import SO101Follower

        joints: dict[str, type] = {f"{joint}.pos": float for joint in JOINTS}
        images = {name: (c.height, c.width, 3) for name, c in self._camera_cfgs.items()}
        return SimRobot(SO101Follower.name, joints, {**joints, **images}, dict(self._camera_cfgs))

    # ------------------------------------------------------------------ lifecycle

    def connect(self) -> None:
        if self.scene_trying or self._scene_snapshot:
            with tempfile.TemporaryDirectory(prefix="armlab-scene-") as folder:
                path = Path(folder) / "scene.yaml"
                assert self.scene_file is not None
                path.write_text(scenefile.dump(self.scene_file), encoding="utf-8")
                self._connect(path)
            self._scene_snapshot = False
        else:
            self._connect()

    def _connect(self, temporary: Path | None = None) -> None:
        with self._lock:
            if self._proc is not None:
                raise RuntimeError("sim arm is already connected")
            self._connected = False
            self._ready = False
            self._has_state = False
            self._closing = False
            self._lost = None
            self._stderr_tail.clear()
            self._stderr_logged = False
            self._scene_seed = None
            self._scene_resets = 0
            self._scene_success = None
            self._scene_seq = self._reset_seq = 0
            self._clock = None
            self._seq = 0
            self._acked_seq = 0
            self._unacked.clear()
            self._pending_goal = None
            self._pending_ctrls.clear()
            self._goal_rad = {j: 0.0 for j in JOINTS}
            self._last_qpos = {j: 0.0 for j in JOINTS}
            self._objects = {}
            self._last_state_at = 0.0
            self._frames.clear()
            self._frame_scenes.clear()
            self._last_observed_stamps.clear()
            self.dup_frames = 0

        user_scene = []
        if temporary is not None:
            assert self.scene_file is not None
            user_scene = [
                "--scene-file",
                str(temporary),
                "--scene-revision",
                scenefile.revision(self.scene_file),
            ]
        elif self.scene_file is not None:
            store = SceneStore()
            try:
                self.scene_file = store.get(self.scene_name)
            except (LookupError, ValueError) as exc:
                why = f'The scene "{self.scene_name}" cannot be used. {exc} Choose another scene.'
                raise SceneUnusable(why) from exc
            file, revision = store.file(self.scene_name), scenefile.revision(self.scene_file)
            user_scene = ["--scene-file", str(file), "--scene-revision", revision]

        root = str(Path(__file__).resolve().parents[2])
        py_path = os.pathsep.join(p for p in (root, os.environ.get("PYTHONPATH")) if p)
        cmd = (
            list(self._command)
            if self._custom_command
            else [
                *self._command,
                *("--angle", self._overview_angle),
                *("--gripper-turn", str(self.gripper_turn)),
                *("--scene", self.scene_name),
                *user_scene,
            ]
        )
        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env={**os.environ, "PYTHONPATH": py_path},
            )
        except OSError as exc:
            raise SimLost(f"could not start sim process: {exc}") from exc
        with self._lock:
            self._proc = proc
            log_thread = threading.Thread(target=self._log_loop, name="armlab-sim-log", daemon=True)
            self._log_thread = log_thread
            self._threads = [
                threading.Thread(target=self._write_loop, name="armlab-sim-in", daemon=True),
                threading.Thread(target=self._read_loop, name="armlab-sim-out", daemon=True),
                log_thread,
            ]
            for t in self._threads:
                t.start()

        deadline = time.monotonic() + self._start_timeout_s
        with self._cond:
            while (
                not self._ready
                or not self._has_state
                or not all(name in self._frames for name in self._camera_cfgs)
            ) and self._lost is None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self._lost = (
                        f"sim process did not become ready within {self._start_timeout_s:g} s"
                    )
                    break
                self._cond.wait(timeout=remaining)
            lost = self._lost
            ready = (
                self._ready
                and self._has_state
                and all(name in self._frames for name in self._camera_cfgs)
            )

        if not ready or lost is not None:
            self.disconnect(torque_off=True)
            raise SimLost(self._append_stderr(lost or "sim process failed to start"))

        with self._lock:
            self._connected = True
            self._goal_rad = dict(self._last_qpos)  # it holds the pose that it starts in
            self._last_state_at = time.perf_counter()
            if self._overview_angle != scene.DEFAULT_OVERVIEW_ANGLE:
                self._enqueue_ctrl(protocol.MSG_ANGLE, {"angle": self._overview_angle})
                self._cond.notify_all()
        self.overview.connect()
        if self.camera is not None:
            self.camera[1].connect()

    def disconnect(self, *, torque_off: bool) -> None:
        self.overview.disconnect()
        if self.camera is not None:
            self.camera[1].disconnect()
        for cam in self.extra_cameras.values():
            cam.disconnect()

        with self._cond:
            self._closing = True
            self._connected = False
            self._pending_goal = None
            proc = self._proc
            threads = list(self._threads)
            self._cond.notify_all()

        if proc is not None:
            try:
                proc.wait(timeout=self._close_timeout_s)
            except subprocess.TimeoutExpired:
                with contextlib.suppress(OSError):
                    proc.kill()
                with contextlib.suppress(OSError, subprocess.TimeoutExpired):
                    proc.wait(timeout=self._close_timeout_s)
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                if stream is not None:
                    with contextlib.suppress(OSError):
                        stream.close()

        for t in threads:
            t.join(timeout=self._close_timeout_s)

        with self._lock:
            self._proc = None
            self._threads.clear()
            self._log_thread = None

    # ------------------------------------------------------------------ worker I/O

    def _require_alive(self) -> None:
        now = time.perf_counter()
        with self._lock:
            if self._lost is not None:
                raise SimLost(self._lost)
            if not self._connected or self._proc is None:
                raise SimLost("sim arm is not connected")
            if self._proc.poll() is not None:
                self._lost = self._append_stderr_locked(
                    f"sim process exited (code {self._proc.returncode})"
                )
                raise SimLost(self._lost)
            if now - self._last_state_at > self._state_timeout_s:
                self._lost = self._append_stderr_locked(
                    f"sim process silent for more than {self._state_timeout_s:g} s"
                )
                raise SimLost(self._lost)
            if self._unacked and now - self._unacked[0][1] > self._state_timeout_s:
                seq = self._unacked[0][0]
                self._lost = self._append_stderr_locked(
                    f"sim process did not apply command {seq} within {self._state_timeout_s:g} s"
                )
                raise SimLost(self._lost)

    def read_positions(self) -> Positions:
        self._require_alive()
        with self._lock:
            qpos = dict(self._last_qpos)
            limits = dict(self._limits_rad)
        return units.radians_to_positions(qpos, limits)

    def live_pose(self) -> dict[str, dict[str, Any]] | None:
        """The arm and the objects at one moment, for showing: a held object must not shake in the
        gripper. Rounded, so that what lies still stays equal. None: not connected."""
        with self._lock:
            if not self._connected or self._lost is not None:
                return None
            qpos, limits, objects = self._last_qpos, self._limits_rad, self._objects
        follower = units.radians_to_positions(qpos, limits)
        return {
            "follower": {joint: round(value, 2) for joint, value in follower.items()},
            "objects": {
                name: [*(round(v, 5) for v in place[:3]), *(round(v, 4) for v in place[3:])]
                for name, place in objects.items()
            },
        }

    def write_goal(self, action: Positions) -> Positions:
        self._require_alive()
        current = self.read_positions()
        bounds = self.joint_limits(0.0)
        sent: Positions = {}
        for joint, value in action.items():
            if joint not in JOINTS:
                continue
            v = float(value)
            if not math.isfinite(v):
                raise ValueError(f"{joint}: goal must be finite, got {value!r}")
            lo, hi = bounds[joint]
            v = min(max(v, lo), hi)
            mrt = self.cfg.max_relative_target
            if mrt is not None:
                v = min(max(v, current[joint] - mrt), current[joint] + mrt)
            sent[joint] = v

        with self._cond:
            if self._lost is not None:
                raise SimLost(self._lost)
            goal_rad = dict(self._goal_rad)
            for j, v in sent.items():
                goal_rad[j] = units.to_radians(j, v, self._limits_rad[j])
            self._goal_rad = goal_rad
            if self._pending_goal is not None:
                old_seq = self._pending_goal[0]
                self._unacked = [(s, t) for (s, t) in self._unacked if s != old_seq]
            self._seq += 1
            self._pending_goal = (self._seq, dict(goal_rad))
            self._unacked.append((self._seq, time.perf_counter()))
            self._cond.notify_all()
        return sent

    def goal_positions(self) -> Positions:
        """Where the arm was sent last. It can be elsewhere: the gripper on what it holds."""
        self._require_alive()
        with self._lock:
            return units.radians_to_positions(self._goal_rad, self._limits_rad)

    def _enqueue_ctrl(
        self, msg_type: str, extra: dict[str, Any] | None = None, *, replace: bool = True
    ) -> None:
        """Queue a control message; ``replace`` drops waiting ones of the same type."""
        dropped = {c["seq"] for c in self._pending_ctrls if replace and c["type"] == msg_type}
        if self._pending_goal is not None:
            dropped.add(self._pending_goal[0])
            self._pending_goal = None
        if dropped:
            self._pending_ctrls = [c for c in self._pending_ctrls if c["seq"] not in dropped]
            self._unacked = [(s, t) for (s, t) in self._unacked if s not in dropped]
        self._seq += 1
        msg: dict[str, Any] = {"type": msg_type, "seq": self._seq}
        if extra:
            msg.update(extra)
        self._pending_ctrls.append(msg)
        self._unacked.append((self._seq, time.perf_counter()))

    def hold(self) -> None:
        self._require_alive()
        with self._cond:
            self._goal_rad = dict(self._last_qpos)
            self._enqueue_ctrl(protocol.MSG_HOLD)
            self._cond.notify_all()

    def torque(self, on: bool) -> None:
        self._require_alive()
        with self._cond:
            if not on:
                self._goal_rad = dict(self._last_qpos)
            self._enqueue_ctrl(protocol.MSG_TORQUE, {"on": bool(on)})
            self._cond.notify_all()

    def set_overview_angle(self, angle: str) -> None:
        if angle not in scene.OVERVIEW_ANGLES:
            raise ValueError(f"angle must be one of {scene.OVERVIEW_ANGLES}, got {angle!r}")
        with self._cond:
            self._overview_angle = angle
            if self._connected and self._lost is None:
                self._enqueue_ctrl(protocol.MSG_ANGLE, {"angle": angle})
                self._cond.notify_all()

    def set_gripper_turn(self, turn: int) -> None:
        """Turn the gripper on its wrist at once and for later connections. The joint values, and
        so what is commanded and recorded, stay the same."""
        if turn not in scene.GRIPPER_TURNS:
            raise ValueError(f"turn must be one of {scene.GRIPPER_TURNS}, got {turn!r}")
        with self._cond:
            self.gripper_turn = turn
            if self._connected and self._lost is None:
                self._enqueue_ctrl(protocol.MSG_GRIPPER, {"turn": turn})
                self._cond.notify_all()

    def set_scene(
        self, name: str, draft: scenefile.SceneFile | None = None, *, trying: bool = True
    ) -> None:
        """Choose a scene for later connections. A supplied saved version (trying=False) is used
        once from memory, even if its file has since changed. ValueError: no usable scene."""
        try:
            file = (
                draft
                if draft is not None
                else (None if name in scene.SCENES else SceneStore().get(name))
            )
        except SceneNotFound as exc:
            raise ValueError(str(exc)) from None
        with self._lock:
            if self._proc is not None:
                raise RuntimeError("the scene cannot change while the sim arm is connected")
            self.scene_name, self.scene_file = name, file
            self.scene_trying = draft is not None and trying
            self._scene_snapshot = draft is not None and not trying

    def keep_scene(self, name: str) -> None:
        """The same table is now saved under this name; no physics change."""
        with self._lock:
            self.scene_name = name
            self.scene_trying = False

    def reset_scene(self, seed: int | None = None) -> int:
        """Put the cube in the place of ``seed`` (random without one); the arm does not move.
        Returns the seed asked for: ``scene_seed`` is a later one if the arm was in the way."""
        if seed is None:
            seed = scene.any_seed(random.SystemRandom())
        elif type(seed) is not int or not 0 <= seed <= scene.MAX_SEED:
            raise ValueError(f"seed must be an integer from 0 to {scene.MAX_SEED}, got {seed!r}")
        self._require_alive()
        with self._cond:
            self._enqueue_ctrl(protocol.MSG_RESET, {"seed": seed}, replace=False)
            self._reset_seq = self._seq
            self._cond.notify_all()
        return seed

    def joint_limits(self, margin_deg: float) -> dict[str, tuple[float, float]]:
        self._require_alive()
        with self._lock:
            limits = dict(self._limits_rad)
        return units.limits_to_arm_units(limits, margin_deg)

    def calibration(self) -> CalibrationInfo:
        self._require_alive()
        with self._lock:
            scene_id = self._scene_id
        return CalibrationInfo(
            calibration_id=f"sim-{scene_id}", match=True, sha256=scene_id, diff={}
        )

    def write_calibration(self) -> None:
        raise RuntimeError("sim arm calibration cannot be written")

    def read_health(self) -> Health:
        self._require_alive()
        lo, hi = self.cfg.expected_voltage
        voltage = 12.5 if lo <= 12.5 <= hi else (lo + hi) / 2.0
        return Health(voltage_v=voltage, temperature_c={j: 30.0 for j in JOINTS})

    def observe(self) -> dict:
        self._require_alive()
        obs: dict[str, Any] = {f"{j}.pos": v for j, v in self.read_positions().items()}
        if self.camera is not None:
            for key, cam in (self.camera, *self.extra_cameras.items()):
                try:
                    frame, _ = cam.read_latest(OBS_MAX_FRAME_AGE_MS)
                except TimeoutError as exc:
                    raise CameraFrameError(f"camera {key!r}: {exc}", key) from exc
                with self._lock:
                    entry = self._frames.get(key)
                    stamp = entry[2] if entry is not None else -1
                    if self._last_observed_stamps.get(key) == stamp:
                        self.dup_frames += 1
                    self._last_observed_stamps[key] = stamp
                obs[key] = frame
        return obs

    def open_extra_camera(self, key: str) -> None:
        self.extra_cameras[key].connect()

    def close_extra_camera(self, key: str) -> None:
        self.extra_cameras[key].disconnect()

    def extra_camera(self, key: str) -> SimCamera:
        """The pictures of a camera other than the primary one."""
        return self.extra_cameras[key]

    def camera_ages(self) -> dict[str, float | None]:
        if self.camera is None:
            return {}
        now = time.perf_counter()
        ages: dict[str, float | None] = {}
        for key, cam in (self.camera, *self.extra_cameras.items()):
            ts = cam.latest_timestamp()
            ages[key] = None if ts is None else max(0.0, now - ts)
        return ages

    def _camera_timestamp(self, name: str) -> float | None:
        with self._lock:
            entry = self._frames.get(name)
            return None if entry is None else entry[1]

    def _camera_frame(self, name: str) -> tuple[np.ndarray | None, float | None]:
        with self._lock:
            if name == "overview":
                self._overview_read_at = time.monotonic()
            entry = self._frames.get(name)
            if entry is None:
                return None, None
            return entry[0], entry[1]

    # ------------------------------------------------------------------ background threads

    def _append_stderr_locked(self, message: str) -> str:
        if self._stderr_tail:
            if not self._stderr_logged:
                self._stderr_logged = True
                log.warning("sim process stderr:\n%s", "\n".join(self._stderr_tail))
            meaningful = [
                line
                for line in self._stderr_tail
                if not line.startswith(("INFO:", "sim server starting"))
            ]
            last_line = meaningful[-1] if meaningful else ""
            if last_line and last_line not in message:
                return f"{message} ({last_line})"
        return message

    def _append_stderr(self, message: str) -> str:
        with self._lock:
            return self._append_stderr_locked(message)

    def _mark_lost(self, message: str) -> None:
        with self._cond:
            if self._lost is None and not self._closing:
                self._lost = self._append_stderr_locked(message)
            self._cond.notify_all()

    def _write_loop(self) -> None:
        proc = self._proc
        assert proc is not None and proc.stdin is not None
        stream = proc.stdin
        last_sent = time.monotonic()
        try:
            while True:
                with self._cond:
                    while (
                        not self._closing
                        and self._lost is None
                        and not self._pending_ctrls
                        and self._pending_goal is None
                    ):
                        wait_s = max(0.005, self._ping_interval_s - (time.monotonic() - last_sent))
                        self._cond.wait(timeout=wait_s)
                        if (
                            not self._closing
                            and self._lost is None
                            and not self._pending_ctrls
                            and self._pending_goal is None
                            and time.monotonic() - last_sent >= self._ping_interval_s
                        ):
                            break
                    if self._closing or self._lost is not None:
                        if self._closing:
                            with contextlib.suppress(OSError, ValueError):
                                protocol.send(stream, {"type": protocol.MSG_CLOSE})
                        return
                    if self._pending_ctrls:
                        msg = self._pending_ctrls.pop(0)
                    elif self._pending_goal is not None:
                        seq, pos = self._pending_goal
                        self._pending_goal = None
                        msg = {"type": protocol.MSG_GOAL, "seq": seq, "positions": pos}
                    else:
                        msg = {"type": protocol.MSG_PING}
                    looked = time.monotonic() - self._overview_read_at < OVERVIEW_WATCHED_S
                    msg["watched"] = looked  # drawn less often while nobody looks
                protocol.send(stream, msg)
                last_sent = time.monotonic()
        except OSError as exc:
            self._mark_lost(f"sim pipe closed: {exc}")
        finally:
            with contextlib.suppress(OSError):
                stream.close()

    def _read_loop(self) -> None:
        proc = self._proc
        assert proc is not None and proc.stdout is not None
        # The process ends when its output closes, and the other thread sees that: the reason is
        # told before.
        with proc.stdout as stream:
            try:
                while True:
                    msg, data = protocol.receive(stream)
                    self._handle_message(msg, data)
            except EOFError:
                reason = "sim process closed its output"
            except Exception as exc:  # noqa: BLE001
                reason = f"sim protocol error: {exc}"
            if self._log_thread is not None:
                self._log_thread.join(timeout=0.2)
            self._mark_lost(reason)

    def _handle_message(self, msg: dict[str, Any], data: bytes) -> None:
        mtype = msg.get("type")
        if mtype == protocol.MSG_ERROR:
            self._mark_lost(str(msg.get("message") or "sim process error"))
            return
        if mtype == protocol.MSG_READY:
            limits_raw = msg.get("limits")
            if not isinstance(limits_raw, dict):
                raise ValueError("sim ready missing limits")
            limits: dict[str, tuple[float, float]] = {}
            for j in JOINTS:
                pair = limits_raw.get(j)
                if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                    raise ValueError(f"sim ready missing limits for {j!r}")
                lo_raw, hi_raw = pair
                if isinstance(lo_raw, bool) or isinstance(hi_raw, bool):
                    raise ValueError(f"sim ready invalid limits for {j!r}")
                lo, hi = float(lo_raw), float(hi_raw)
                if not (math.isfinite(lo) and math.isfinite(hi) and lo < hi):
                    raise ValueError(f"sim ready invalid limits for {j!r}: {pair!r}")
                limits[j] = (lo, hi)
            with self._cond:
                self._limits_rad = limits
                self._scene_id = str(msg.get("scene_id") or "sim")
                self._mujoco = str(msg["mujoco"]) if msg.get("mujoco") else None
                self._ready = True
                self._last_state_at = time.perf_counter()
                self._cond.notify_all()
            return
        if mtype != protocol.MSG_STATE:
            raise ValueError(f"unexpected sim message type: {mtype!r}")

        now = time.perf_counter()
        seq = msg.get("seq", 0)
        if isinstance(seq, bool) or not isinstance(seq, int) or seq < 0:
            raise ValueError(f"invalid sim state seq: {seq!r}")

        qpos_raw = msg.get("qpos")
        if not isinstance(qpos_raw, dict):
            raise ValueError("sim state missing qpos")
        qpos: dict[str, float] = {}
        for j in JOINTS:
            val = qpos_raw.get(j)
            if isinstance(val, bool) or not isinstance(val, (int, float)):
                raise ValueError(f"sim state missing or invalid joint {j!r}")
            fval = float(val)
            if not math.isfinite(fval):
                raise ValueError(f"sim state non-finite joint {j!r}")
            qpos[j] = fval

        scene_raw = msg.get("scene")  # absent from older processes
        if scene_raw is not None:
            values = (
                [scene_raw.get("seed"), scene_raw.get("resets"), scene_raw.get("seq", 0)]
                if type(scene_raw) is dict
                else []
            )
            success = scene_raw.get("success") if values else None
            if (
                len(values) != 3
                or any(type(v) is not int or v < 0 for v in values)
                or type(success) not in (bool, type(None))
            ):
                raise ValueError(f"invalid sim state scene: {scene_raw!r}")
        clock_raw = msg.get("clock")
        if clock_raw is not None and not (
            type(clock_raw) is list
            and len(clock_raw) == 2
            and all(type(v) in (int, float) and math.isfinite(v) for v in clock_raw)
        ):
            raise ValueError(f"invalid sim state clock: {clock_raw!r}")

        objects_raw = msg.get("objects")
        if objects_raw is None:  # an older process
            objects_raw = {}
        if type(objects_raw) is not dict or not all(
            type(place) is list
            and len(place) == 7
            and all(type(v) in (int, float) and math.isfinite(v) for v in place)
            for place in objects_raw.values()
        ):
            raise ValueError(f"invalid sim state objects: {objects_raw!r}")

        frames_meta = msg.get("frames") or {}
        if not isinstance(frames_meta, dict):
            raise ValueError("sim state frames must be a dict")
        decoded: dict[str, tuple[np.ndarray, float, int]] = {}
        drawn: dict[str, int] = {}
        offset = 0
        for name, meta in frames_meta.items():
            shape = tuple(int(x) for x in meta["shape"])
            if len(shape) != 3 or any(x <= 0 for x in shape):
                raise ValueError(f"invalid frame shape for {name!r}: {shape!r}")
            cfg = self.overview.cfg if name == "overview" else self._camera_cfgs.get(name)
            if cfg is not None and shape != (cfg.height, cfg.width, 3):
                raise ValueError(
                    f"camera {name!r} shape {shape} does not match {(cfg.height, cfg.width, 3)}"
                )
            size = math.prod(shape)
            if offset + size > len(data):
                raise ValueError(f"truncated frame payload for {name!r}")
            arr = (
                np.frombuffer(data, dtype=np.uint8, count=size, offset=offset).reshape(shape).copy()
            )
            arr.setflags(write=False)
            offset += size
            age_s = max(0.0, float(meta.get("age_s", 0.0)))
            stamp = int(meta.get("stamp", 0))
            decoded[name] = (arr, now - age_s, stamp)
            drawn[name] = int(meta.get("scene", 0))

        with self._cond:
            self._last_qpos, self._objects = qpos, objects_raw
            if not self._has_state:
                self._goal_rad = dict(qpos)
                self._has_state = True
            self._last_state_at = now
            if scene_raw is not None:
                self._scene_seed, self._scene_resets, self._scene_seq = values
                self._scene_success = success
            if clock_raw is not None:
                self._clock = (float(clock_raw[0]), float(clock_raw[1]))
            self._frame_scenes.update(drawn)
            self._acked_seq = max(self._acked_seq, seq)
            self._unacked = [(s, t) for (s, t) in self._unacked if s > self._acked_seq]
            for name, (arr, ts, stamp) in decoded.items():
                prev = self._frames.get(name)
                if prev is not None and prev[2] == stamp:
                    # Reused frame: keep older timestamp unless server reported an even older age.
                    self._frames[name] = (prev[0], min(prev[1], ts), stamp)
                else:
                    self._frames[name] = (arr, ts, stamp)
            self._cond.notify_all()

    def _log_loop(self) -> None:
        proc = self._proc
        assert proc is not None and proc.stderr is not None
        try:
            with proc.stderr:
                for raw in proc.stderr:
                    line = raw.decode("utf-8", errors="replace").rstrip()
                    if line:
                        with self._lock:
                            self._stderr_tail.append(line)
                        log.debug("sim: %s", line)
        except OSError:
            pass


def build_sim(
    robot: ArmConfig, cameras: dict[str, CameraConfig]
) -> tuple[SimArm, SimCamera | None]:
    """Construct a :class:`SimArm` and optional primary :class:`SimCamera`."""
    arm = SimArm(robot, cameras=cameras)
    primary = arm.camera[1] if arm.camera is not None else None
    return arm, primary
