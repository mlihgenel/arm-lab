"""Real hardware backend on top of LeRobot (docs/architecture.md).

All LeRobot imports are lazy (inside functions) so the package imports on machines without
LeRobot, and LeRobot (with PyTorch) is only loaded on the first connect: an idle agent stays
small on a computer that is also used for other work. Only the worker thread calls these
methods; ``LeRobotCamera.read_latest`` is the one documented exception (a non-blocking,
lock-protected peek used by the preview).

Connection deliberately does NOT use ``robot.connect()``:
- ``connect(calibrate=True)`` prompts with ``input()`` on a calibration mismatch, and
- ``configure()`` re-enables follower torque, which would jump to a stale Goal_Position.
Instead: open the bus, compare calibration, and only when it matches write
``Goal_Position := Present_Position`` before ``configure()`` (so torque comes on in place).
"""

from __future__ import annotations

import hashlib
import logging
import re
import statistics
import subprocess
import time
from pathlib import Path
from typing import Any

from armlab import serialports
from armlab.config import ArmConfig, CameraConfig
from armlab.hw import lerobot_compat
from armlab.hw.base import (
    OBS_MAX_FRAME_AGE_MS,
    CalibrationInfo,
    CameraFrameError,
    Health,
    Positions,
    limits_from_ranges,
)

log = logging.getLogger(__name__)

CONNECT_ATTEMPTS = 3
CONNECT_RETRY_DELAY_S = 0.15

CALIB_FIELDS = ("homing_offset", "range_min", "range_max")


class _HoldUnconfirmed(RuntimeError):
    """Abort connect if any follower joint could not be put back into hold."""


def _transient_bus_error(exc: Exception) -> bool:
    if isinstance(exc, _HoldUnconfirmed):
        return False
    message = str(exc).lower()
    if "could not connect on port" in message:
        # Both versions wrap port-open errors. 0.4 also wraps ConnectionError
        # from its subsequent handshake with exactly the same port-open message.
        return isinstance(exc.__cause__, ConnectionError)
    return (
        isinstance(exc, ConnectionError) or "txrxresult" in message or "no status packet" in message
    )


def _strip(d: dict[str, Any]) -> dict[str, float]:
    return {k.removesuffix(".pos"): float(v) for k, v in d.items()}


class LeRobotArm:
    """SO-101 follower or leader arm."""

    def __init__(
        self,
        role: str,
        cfg: ArmConfig,
        calibration_root: str | None,
        cameras: dict[str, CameraConfig] | None = None,
    ) -> None:
        self.role = role
        self.cfg = cfg
        self.connect_jump_raw: int | None = None  # max |Present before - after| at connect
        self.configured = False
        self.dup_frames = 0  # recording observations that reused the previous camera frame
        self._last_frame_stamps: dict[str, float] = {}
        self._seen_stamps: dict[str, float | None] = {}  # newest capture per camera, for status
        self._calibration_root = calibration_root
        self._cameras = cameras or {}
        self._unreleased_cameras: dict[str, Any] = {}
        self._dev: Any = None

    @property
    def dev(self) -> Any:
        """The LeRobot robot/teleoperator object, created (and LeRobot imported) on first use."""
        if self._dev is None:
            self._dev = self._build()
        return self._dev

    @dev.setter
    def dev(self, value: Any) -> None:
        self._dev = value

    def _build(self) -> Any:
        # One clear sentence (missing, unsupported release, Python too new) instead of an
        # import error from deep inside LeRobot.
        if problem := lerobot_compat.problem(lerobot_compat.installed_version()):
            raise RuntimeError(f"{problem} (see docs/install.md)")
        cfg, calibration_root = self.cfg, self._calibration_root
        log.info("%s: loading LeRobot", self.role)
        if self.role == "follower":
            from lerobot.robots.so_follower import SO101Follower, SO101FollowerConfig

            cam_cfgs = {k: _opencv_config(c) for k, c in self._cameras.items()}
            return SO101Follower(
                SO101FollowerConfig(
                    port=cfg.port,
                    id=cfg.id,
                    calibration_dir=_calib_dir(calibration_root, "robots", "so_follower"),
                    cameras=cam_cfgs,
                    max_relative_target=cfg.max_relative_target,
                    disable_torque_on_disconnect=cfg.disable_torque_on_disconnect,
                )
            )
        from lerobot.teleoperators.so_leader import SO101Leader, SO101LeaderConfig

        return SO101Leader(
            SO101LeaderConfig(
                port=cfg.port,
                id=cfg.id,
                calibration_dir=_calib_dir(calibration_root, "teleoperators", "so_leader"),
            )
        )

    @property
    def bus(self):
        return self.dev.bus

    # ------------------------------------------------------------------ connection

    def connect(self) -> None:
        self.configured = False
        self.connect_jump_raw = None
        for attempt in range(1, CONNECT_ATTEMPTS + 1):
            if mismatch := serialports.serial_mismatch(self.cfg.port, self.cfg.usb_serial):
                raise RuntimeError(f"{self.role}: {mismatch}")  # before opening a motor port
            bus = self.bus
            if lerobot_compat.port_is_open(bus) and not self._force_close():
                raise RuntimeError("previous motor port could not be closed")
            try:
                self._connect_once()
                if attempt > 1:
                    log.warning(
                        "%s connect attempt %d/%d completed", self.role, attempt, CONNECT_ATTEMPTS
                    )
                return
            except Exception as exc:
                if not self._force_close():  # no motor writes during cleanup
                    raise RuntimeError("motor port could not be closed") from exc
                log.warning(
                    "%s connect attempt %d/%d: %s", self.role, attempt, CONNECT_ATTEMPTS, exc
                )
                if not _transient_bus_error(exc):
                    raise
                if attempt == CONNECT_ATTEMPTS:
                    raise ConnectionError(
                        f"{self.role} failed after {attempt} attempts: {exc}"
                    ) from exc
                time.sleep(CONNECT_RETRY_DELAY_S)

    def _connect_once(self) -> None:
        self.bus.connect()
        if not self._calibration_matches():
            log.warning("%s: calibration mismatch, torque untouched, not configured", self.role)
            return
        before = self.bus.sync_read("Present_Position", normalize=False)
        if self.role == "follower":
            # Make "torque on" mean "stay here" before configure() enables torque.
            self.bus.sync_write("Goal_Position", before, normalize=False)
        try:
            self.dev.configure()
        except Exception as exc:
            if self.role == "follower":
                self._restore_follower_hold(exc)
            raise
        after = self.bus.sync_read("Present_Position", normalize=False)
        self.connect_jump_raw = max(abs(after[m] - before[m]) for m in before)
        self.configured = True
        log.info("%s connected (connect jump %d raw ticks)", self.role, self.connect_jump_raw)

    def _restore_follower_hold(self, configure_error: Exception) -> None:
        # A joint may have sagged since the initial sync_write. Require its own
        # acknowledged goal write before enabling it, and still try every other joint.
        failed = []
        for motor in self.bus.motors:
            try:
                present = self.bus.read("Present_Position", motor, normalize=False, num_retry=2)
                self.bus.write("Goal_Position", motor, present, normalize=False, num_retry=2)
                self.bus.enable_torque(motor, num_retry=2)
            except Exception as exc:
                failed.append(f"{motor}: {exc}")
        if failed:
            raise _HoldUnconfirmed(
                f"{self.role} configure failed: {configure_error}. "
                f"Could not confirm holding torque on {', '.join(failed)}"
            ) from configure_error

    def disconnect(self, *, torque_off: bool) -> None:
        if self._dev is None:
            return  # never connected: nothing to close (and no reason to load LeRobot)
        try:
            if self.bus.is_connected:
                self.bus.disconnect(disable_torque=torque_off)
        except Exception as exc:
            log.warning("%s: stopping motors at disconnect failed: %s", self.role, exc)
        finally:
            # A dead port (unplugged USB) makes disconnect() fail half-way; always end closed.
            released = self._force_close()
            self.configured = False
        if not released:
            raise OSError("motor port could not be closed")

    def _force_close(self) -> bool:
        return lerobot_compat.force_close(self.bus)

    # ------------------------------------------------------------------ calibration

    def _calibration_matches(self) -> bool:
        return bool(self.dev.calibration) and self.bus.is_calibrated

    def calibration(self) -> CalibrationInfo:
        fpath = Path(self.dev.calibration_fpath)
        sha = hashlib.sha256(fpath.read_bytes()).hexdigest() if fpath.is_file() else None
        file_cal = self.dev.calibration
        if not file_cal:
            return CalibrationInfo(self.cfg.id, match=False, sha256=None, diff={})
        motor_cal = self.bus.read_calibration()
        diff: dict[str, dict[str, tuple[int, int]]] = {}
        for joint, fc in file_cal.items():
            mc = motor_cal.get(joint)
            if mc is None:
                continue
            fields = {
                f: (int(getattr(fc, f)), int(getattr(mc, f)))
                for f in CALIB_FIELDS
                if getattr(fc, f) != getattr(mc, f)
            }
            if fields:
                diff[joint] = fields
        match = self.bus.is_calibrated
        return CalibrationInfo(self.cfg.id, match=match, sha256=sha, diff={} if match else diff)

    def write_calibration(self) -> None:
        if not self.dev.calibration:
            path = self.dev.calibration_fpath
            raise RuntimeError(f"{self.role}: calibration file missing ({path})")
        log.warning("%s: writing calibration file values to the motors", self.role)
        self.bus.write_calibration(self.dev.calibration)

    # ------------------------------------------------------------------ I/O

    def read_positions(self) -> Positions:
        if not self.dev.calibration:
            return {}  # cannot normalise without a calibration file
        return _strip(self.bus.sync_read("Present_Position"))

    def observe(self) -> dict:
        """Recording observation without blocking on the camera.

        LeRobot's ``get_observation()`` uses ``async_read``, which waits for the *next* frame
        (up to a camera period, ~33 ms) and locked the control loop to the camera. Here the
        positions are read from the bus and each camera contributes its newest frame via
        a nonblocking peek; reuse of the same capture timestamp is counted in ``dup_frames``.
        Raises TimeoutError if a frame is older than ``OBS_MAX_FRAME_AGE_MS``.
        """
        obs: dict = {f"{k}.pos": v for k, v in self.bus.sync_read("Present_Position").items()}
        for key, cam in self.dev.cameras.items():
            frame, stamp = _read_camera_frame(cam, OBS_MAX_FRAME_AGE_MS, key)
            if self._last_frame_stamps.get(key) == stamp:
                self.dup_frames += 1
            self._last_frame_stamps[key] = stamp
            obs[key] = frame
        return obs

    def connect_extra_cameras(self, primary: str | None) -> dict[str, str]:
        """Open every configured camera but the primary one, which the worker owns (and can
        reopen on its own). Returns ``{camera: why}`` for the ones that did not open."""
        failed: dict[str, str] = {}
        for key, cam in self.dev.cameras.items():
            if key == primary:
                continue
            try:
                self._check_camera_release(key, cam)
                if not cam.is_connected:
                    cam.connect()
            except Exception as exc:  # noqa: BLE001 - one dead camera must not stop the others
                failed[key] = f"{type(exc).__name__}: {exc}"
        return failed

    def disconnect_extra_cameras(self, primary: str | None) -> bool:
        if self._dev is None:
            return True
        released = True
        for key, cam in self._dev.cameras.items():
            if key == primary:
                continue
            try:  # also after the device vanished: the reader thread may outlive the connection
                self._disconnect_camera(key, cam)
            except Exception as exc:  # noqa: BLE001
                released = False
                log.warning("camera %s disconnect failed: %s", key, exc)
        self._seen_stamps.clear()
        return released

    def _check_camera_release(self, key: str, cam: Any, *, closing: bool = False) -> None:
        if key not in self._unreleased_cameras:
            return
        reader = self._unreleased_cameras[key]
        current = getattr(cam, "thread", None)
        if any(t is not None and t.is_alive() for t in (reader, current)):
            raise RuntimeError("previous camera release could not be confirmed")
        if not cam.is_connected:
            del self._unreleased_cameras[key]
        elif not closing:
            raise RuntimeError("previous camera release could not be confirmed")

    def _disconnect_camera(self, key: str, cam: Any) -> None:
        self._check_camera_release(key, cam, closing=True)
        reader = getattr(cam, "thread", None)
        if cam.is_connected or reader is not None:
            try:
                cam.disconnect()
                if cam.is_connected or (reader is not None and reader.is_alive()):
                    raise RuntimeError("camera reader did not stop")
            except Exception:
                self._unreleased_cameras[key] = reader
                raise
        self._unreleased_cameras.pop(key, None)

    def camera_ages(self) -> dict[str, float | None]:
        """Seconds since each configured camera's newest capture (None: no frame or not open).

        Never waits: if a capture thread holds a camera's lock, the previous timestamp is used,
        so reading the status cannot delay an emergency stop."""
        if self._dev is None:
            return {}
        now = time.perf_counter()
        ages: dict[str, float | None] = {}
        for key, cam in self._dev.cameras.items():
            if not cam.is_connected:
                self._seen_stamps.pop(key, None)
                ages[key] = None
                continue
            if cam.frame_lock.acquire(blocking=False):
                try:
                    self._seen_stamps[key] = cam.latest_timestamp
                finally:
                    cam.frame_lock.release()
            stamp = self._seen_stamps.get(key)
            ages[key] = None if stamp is None else max(0.0, now - stamp)
        return ages

    def write_goal(self, action: Positions) -> Positions:
        if self.role != "follower":
            raise RuntimeError("only the follower accepts goals")
        if not self.configured:
            raise RuntimeError("follower is not configured (calibration mismatch?)")
        sent = lerobot_compat.send_action(self.dev, {f"{k}.pos": v for k, v in action.items()})
        return _strip(sent)

    def read_health(self) -> Health:
        volts = self.bus.sync_read("Present_Voltage", normalize=False)
        temps = self.bus.sync_read("Present_Temperature", normalize=False)
        # Present_Voltage is in 0.1 V units (e.g. 125 -> 12.5 V); median ignores one odd servo.
        return Health(
            voltage_v=statistics.median(volts.values()) / 10.0,
            temperature_c={k: float(v) for k, v in temps.items()},
        )

    def joint_limits(self, margin_deg: float) -> dict[str, tuple[float, float]]:
        cal = self.dev.calibration
        ranges = {j: (int(c.range_min), int(c.range_max)) for j, c in cal.items()}
        return limits_from_ranges(ranges, margin_deg)

    def hold(self) -> None:
        """Goal := Present (raw, no clipping). Does not change the torque state."""
        present = self.bus.sync_read("Present_Position", normalize=False)
        self.bus.sync_write("Goal_Position", present, normalize=False)

    def torque(self, on: bool) -> None:
        if on:
            if self.role == "follower":
                self.hold()
            self.bus.enable_torque()
        else:
            self.bus.disable_torque()


# A capture thread holds the lock only while it swaps two fields. If it is held longer, something
# is wrong with that camera: the control loop must not wait for it (a wait past the control-tick
# limit latches an emergency stop and delays handling a real one).
FRAME_LOCK_WAIT_S = 0.01


def _read_camera_frame(cam: Any, max_age_ms: float, key: str | None = None):
    # LeRobot OpenCVCamera publishes both fields together under this lock. Its public
    # read_latest returns only the image, so a second timestamp read can race capture.
    name = f"camera {key!r}" if key else str(cam)
    if not cam.is_connected:
        raise CameraFrameError(f"{name} is not connected", key)
    if not cam.frame_lock.acquire(timeout=FRAME_LOCK_WAIT_S):
        raise CameraFrameError(f"{name}: frame lock busy", key)
    try:
        frame, stamp = cam.latest_frame, cam.latest_timestamp
    finally:
        cam.frame_lock.release()
    if frame is None or stamp is None:
        raise CameraFrameError(f"{name}: no camera frame", key)
    age_ms = (time.perf_counter() - stamp) * 1000
    if age_ms > max_age_ms:
        raise CameraFrameError(f"{name}: frame is {age_ms:.1f} ms old (limit {max_age_ms} ms)", key)
    return frame, stamp


class LeRobotCamera:
    """Wraps a camera owned by the follower robot (so recording can use get_observation())."""

    def __init__(self, arm: LeRobotArm, key: str) -> None:
        self.arm = arm
        self.key = key
        self._last_stamp: float | None = None  # used while the capture thread holds the lock

    @property
    def cam(self) -> Any:  # the arm builds its LeRobot object (and cameras) on first connect
        return self.arm.dev.cameras[self.key]

    def connect(self) -> None:
        self.arm._check_camera_release(self.key, self.cam)
        if not self.cam.is_connected:
            self.cam.connect()

    def read_latest(self, max_age_ms: float):
        return _read_camera_frame(self.cam, max_age_ms, self.key)

    def latest_timestamp(self) -> float | None:
        cam = self.cam
        if cam.frame_lock.acquire(timeout=FRAME_LOCK_WAIT_S):
            try:
                self._last_stamp = cam.latest_timestamp
            finally:
                cam.frame_lock.release()
        return self._last_stamp

    def disconnect(self) -> None:
        if self.arm._dev is None:
            return
        # Also after the device vanished: its reader thread may have died while the capture
        # object still looks open (or the other way round).
        self.arm._disconnect_camera(self.key, self.cam)


def _calib_dir(root: str | None, kind: str, name: str) -> Path | None:
    return None if root is None else Path(root).expanduser() / kind / name


def _opencv_config(c: CameraConfig):
    from lerobot.cameras.opencv import OpenCVCameraConfig

    return OpenCVCameraConfig(
        index_or_path=int(c.path) if re.fullmatch(r"[0-9]+", c.path) else Path(c.path),
        fps=c.fps,
        width=c.width,
        height=c.height,
        fourcc=c.fourcc,
    )


def lerobot_versions() -> dict[str, str | None]:
    """LeRobot version (and git commit for a source checkout) without importing LeRobot."""
    import importlib.metadata
    import importlib.util

    try:
        version: str | None = importlib.metadata.version("lerobot")
        spec = importlib.util.find_spec("lerobot")
    except (importlib.metadata.PackageNotFoundError, ImportError, ValueError):
        return {"lerobot": None, "lerobot_commit": None}
    commit = None
    if spec is None or spec.origin is None:
        return {"lerobot": version, "lerobot_commit": None}
    src = Path(spec.origin).resolve().parents[2]  # .../lerobot/src/lerobot -> repo root
    if not (src / ".git").exists():
        return {"lerobot": version, "lerobot_commit": None}  # installed from a wheel
    try:
        out = subprocess.run(
            ["git", "-C", str(src), "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            timeout=3,
        )
        commit = out.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        pass
    return {"lerobot": version, "lerobot_commit": commit}
