"""Mock arm and camera backends with fault injection (docs/architecture.md).

Pure Python + numpy; no LeRobot, no hardware. Only the worker thread calls these methods.
"""

from __future__ import annotations

import math
import threading
import time

import numpy as np

from armlab.config import ArmConfig, CameraConfig
from armlab.hw.base import (
    JOINTS,
    OBS_MAX_FRAME_AGE_MS,
    CalibrationInfo,
    CameraFrameError,
    Health,
    Positions,
    limits_from_ranges,
)

FAULTS: frozenset[str] = frozenset(
    {
        "overtemp",
        "undervolt",
        "calib_mismatch",
        "camera_stall",
        "camera2_stall",  # every camera but the first stops delivering frames
        "camera_open_fails",  # the cameras after the first cannot be opened
        "port_swap",
        "slow_save",
        "leader_still",
        "policy_dies",  # these four belong to the practice model, see policy_server
        "policy_hangs",
        "policy_nan",
        "policy_slow",
    }
)

REST_POSE: Positions = {
    "shoulder_pan": 0.0,
    "shoulder_lift": -89.8,
    "elbow_flex": 89.9,
    "wrist_flex": 0.0,
    "wrist_roll": 0.0,
    "gripper": 7.0,
}
_FOLLOWER_TAU_S = 0.05  # first-order lag time constant
_MISMATCH_DIFF: dict[str, dict[str, tuple[int, int]]] = {
    "shoulder_pan": {"homing_offset": (100, 120)},
    "elbow_flex": {"range_min": (900, 950)},
}


def parse_faults(spec: str | None) -> frozenset[str]:
    """Parse ``"overtemp,camera_stall"`` into a set of fault names; reject unknown names."""
    if not spec:
        return frozenset()
    names = {s.strip() for s in spec.split(",") if s.strip()}
    # ``camera_stall:wrist`` stops one camera by its name in the device file
    named = {n for n in names if n.startswith("camera_stall:") and n != "camera_stall:"}
    unknown = sorted(names - named - FAULTS)
    if unknown:
        raise ValueError(
            f"unknown fault(s) {unknown}; valid: {sorted(FAULTS)} or camera_stall:NAME"
        )
    return frozenset(names)


_RANGE = (1024, 3072)  # mock calibration: every joint spans half a turn (raw ticks)
_SERVO_LIMITS = limits_from_ranges({j: _RANGE for j in JOINTS}, 0.0)  # what the servos enforce


class MockArm:
    """Simulated SO-101 arm. Leader moves as sinusoids; follower lags behind its goal."""

    def __init__(
        self,
        role: str,
        cfg: ArmConfig,
        *,
        faults: frozenset[str] | set[str] = frozenset(),
        leader: MockArm | None = None,
        call_log: list[tuple[str, str]] | None = None,
    ) -> None:
        if role not in ("follower", "leader"):
            raise ValueError(f"role must be 'follower' or 'leader', got {role!r}")
        self.role = role
        self.cfg = cfg
        self.faults = frozenset(faults)
        self.leader = leader
        self.camera: tuple[str, MockCamera] | None = None
        self.extra_cameras: dict[str, MockCamera] = {}  # the cameras after the first one
        self.call_log = call_log
        self.connected = False
        self.torque_on = False
        self.goal: Positions = dict(REST_POSE)
        self.voltage_v: float = 12.5 if role == "follower" else 5.5
        self.temp_c: dict[str, float] = {j: 27.0 for j in JOINTS}
        self._pos: Positions = dict(REST_POSE)
        self._last_update = time.perf_counter()
        self._calib_fixed = False

    def _log(self, name: str) -> None:
        if self.call_log is not None:
            self.call_log.append((threading.current_thread().name, name))

    def connect(self) -> None:
        self._log("connect")
        self.connected = True
        self.torque_on = self.role == "follower"
        self._last_update = time.perf_counter()

    def disconnect(self, *, torque_off: bool) -> None:
        self._log("disconnect")
        self.connected = False
        if torque_off:
            self.torque_on = False

    def calibration(self) -> CalibrationInfo:
        self._log("calibration")
        cid = self.cfg.id
        if "calib_mismatch" in self.faults and not self._calib_fixed:
            diff = {j: dict(f) for j, f in _MISMATCH_DIFF.items()}
            return CalibrationInfo(cid, False, "mock-" + cid, diff)
        return CalibrationInfo(cid, True, "mock-" + cid, {})

    def write_calibration(self) -> None:
        self._log("write_calibration")
        self._calib_fixed = True

    def _leader_positions(self) -> Positions:
        if "leader_still" in self.faults:
            return dict(REST_POSE)
        t = time.perf_counter()
        out: Positions = {}
        for i, joint in enumerate(JOINTS):
            s = math.sin(2 * math.pi * (0.1 + 0.03 * i) * t + i * 1.0)
            if joint == "gripper":
                out[joint] = 50.0 + 45.0 * s
            else:
                out[joint] = 60.0 * s
        return out

    def _advance(self) -> None:
        """Move follower positions toward the goal with a first-order lag."""
        now = time.perf_counter()
        dt = max(0.0, now - self._last_update)
        self._last_update = now
        alpha = 1.0 - math.exp(-dt / _FOLLOWER_TAU_S)
        for j in JOINTS:
            self._pos[j] += (self.goal[j] - self._pos[j]) * alpha

    def read_positions(self) -> Positions:
        self._log("read_positions")
        return self._positions()

    def _positions(self) -> Positions:
        if self.role == "leader":
            return self._leader_positions()
        self._advance()
        return dict(self._pos)

    def write_goal(self, action: Positions) -> Positions:
        self._log("write_goal")
        current = self._positions()
        sent: Positions = {}
        for joint, value in action.items():
            if joint not in JOINTS:
                continue
            lo, hi = _SERVO_LIMITS[joint]
            v = min(max(float(value), lo), hi)
            mrt = self.cfg.max_relative_target
            if mrt is not None:
                v = min(max(v, current[joint] - mrt), current[joint] + mrt)
            sent[joint] = v
        self.goal.update(sent)
        return sent

    def goal_positions(self) -> Positions:
        return dict(self.goal)

    def read_health(self) -> Health:
        self._log("read_health")
        voltage = self.voltage_v
        temps = dict(self.temp_c)
        if "port_swap" in self.faults:
            voltage = 5.5 if self.role == "follower" else 12.5
        if "undervolt" in self.faults:
            voltage = 10.0 if self.role == "follower" else 4.0
        if "overtemp" in self.faults:
            temps = {j: 72.0 for j in JOINTS}
        return Health(voltage_v=voltage, temperature_c=temps)

    def observe(self) -> dict:
        self._log("observe")
        if not self.connected:
            raise ConnectionError("mock arm not connected")
        obs: dict = {f"{j}.pos": v for j, v in self._positions().items()}
        if self.camera is None:
            obs["front"] = np.zeros((48, 64, 3), dtype=np.uint8)
        else:
            for key, camera in (self.camera, *self.extra_cameras.items()):
                try:
                    obs[key], _ = camera.read_latest(OBS_MAX_FRAME_AGE_MS)
                except TimeoutError as exc:
                    raise CameraFrameError(f"camera {key!r}: {exc}", key) from exc
        return obs

    def open_extra_camera(self, key: str) -> None:
        """Like the real arm: the cameras after the primary one are opened one by one."""
        camera = self.extra_cameras[key]
        if "open_fails" in camera.faults:
            raise ConnectionError("mock camera cannot be opened")
        camera.connect()

    def close_extra_camera(self, key: str) -> None:
        self.extra_cameras[key].disconnect()

    def extra_camera(self, key: str) -> MockCamera:
        """The pictures of a camera other than the primary one."""
        return self.extra_cameras[key]

    def camera_ages(self) -> dict[str, float | None]:
        """Seconds since each configured camera's newest capture (None: no frame)."""
        if self.camera is None:
            return {}
        now = time.perf_counter()
        ages: dict[str, float | None] = {}
        for key, camera in (self.camera, *self.extra_cameras.items()):
            stamp = camera.latest_timestamp()
            ages[key] = None if stamp is None else max(0.0, now - stamp)
        return ages

    def joint_limits(self, margin_deg: float) -> dict[str, tuple[float, float]]:
        self._log("joint_limits")
        return limits_from_ranges({j: _RANGE for j in JOINTS}, margin_deg)

    def hold(self) -> None:
        self._log("hold")
        self.goal = self._positions()
        self._pos = dict(self.goal)  # goal := present; torque is left as it is (like the real arm)

    def torque(self, on: bool) -> None:
        self._log("torque")
        self.torque_on = on


class MockCamera:
    """Synthetic RGB camera producing a moving bar pattern."""

    def __init__(
        self,
        cfg: CameraConfig,
        *,
        faults: frozenset[str] | set[str] = frozenset(),
        call_log: list[tuple[str, str]] | None = None,
    ) -> None:
        self.cfg = cfg
        self.faults = frozenset(faults)
        self.call_log = call_log
        self.connected = False
        self._first: tuple[np.ndarray, float] | None = None
        self._cache: tuple[np.ndarray, float] | None = None

    def _log(self, name: str) -> None:
        if self.call_log is not None:
            self.call_log.append((threading.current_thread().name, name))

    def _frame(self, ts: float) -> tuple[np.ndarray, float]:
        """The pattern for one camera timestamp. It is made once: the worker's observation and the
        preview ask for the same frame, and synthesising it twice cost more than the control
        loop. The array is read-only, as it is shared. (Two threads asking for the same new
        timestamp at once may both synthesise it; the result is the same.)"""
        cached = self._cache
        if cached is not None and cached[1] == ts:
            return cached
        frame, ts = self._synthesise(ts)
        frame.setflags(write=False)
        self._cache = (frame, ts)
        return frame, ts

    def _synthesise(self, ts: float) -> tuple[np.ndarray, float]:
        h, w = self.cfg.height, self.cfg.width
        x = np.arange(w, dtype=np.int64)
        shift = int(ts * 120)
        r = ((x + shift) % w) * 255 // max(w - 1, 1)
        g = (x * 2 + shift) % 256
        b = np.where(((x + shift) // 32) % 2 == 0, 255, 0)
        row = np.stack([r, g, b], axis=-1).astype(np.uint8)  # (w, 3)
        frame = np.broadcast_to(row, (h, w, 3)).copy()
        y = np.arange(h, dtype=np.int64)
        frame[:, :, 1] = ((frame[:, :, 1].astype(np.int64) + y[:, None]) % 256).astype(np.uint8)
        return frame, ts

    def connect(self) -> None:
        self._log("connect")
        self.connected = True
        self._first = self._frame(time.perf_counter())

    def latest_timestamp(self) -> float | None:
        first = self._first
        if not self.connected or first is None:
            return None
        start = first[1]
        if "camera_stall" in self.faults:
            return start
        fps = max(self.cfg.fps, 1)
        return start + int((time.perf_counter() - start) * fps) / fps

    def read_latest(self, max_age_ms: float) -> tuple[np.ndarray, float]:
        self._log("read_latest")
        if not self.connected or self._first is None:
            raise TimeoutError("camera not connected")
        ts = self.latest_timestamp()
        if ts is None or (time.perf_counter() - ts) * 1000 > max_age_ms:
            raise TimeoutError(f"no frame newer than {max_age_ms} ms")
        if "camera_stall" in self.faults:
            return self._first
        return self._frame(ts)

    def disconnect(self) -> None:
        self._log("disconnect")
        self.connected = False
