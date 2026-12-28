"""Setup mode: the panel's first-run wizard (Ports → Cameras → Calibration).

``armlab setup --web`` starts the same panel server as the agent, but with no arm and no worker
thread. Nothing here opens a serial port or moves an arm: ports are only *listed* (the user
unplugs a cable, the list changes), and a camera is opened only when the user presses *Preview*,
once, for one frame. The wizard ends in :func:`armlab.cli.setup.write_device_file`, the same
function the terminal uses, so both accept and refuse the same things.

The panel's pairing, origin and one-operator rules are unchanged: they live in
``armlab.web.app.create_app``, which this module plugs into through :class:`SetupWorker`.
"""

from __future__ import annotations

import base64
import concurrent.futures
import hashlib
import json
import logging
import platform
import secrets
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from armlab import (
    calibcheck,
    calibfiles,
    calibsession,
    cameradetect,
    camerasetup,
    oscompat,
    paths,
    portsetup,
    serialports,
)
from armlab.cli import setup as cli_setup
from armlab.config import DeviceConfig
from armlab.hw.base import JOINTS
from armlab.protocol import Ack, Command, ErrorCode, ErrorMsg, State, StatusSnapshot
from armlab.serialports import SerialPort

log = logging.getLogger("armlab.setup")

ROLES = ("follower", "leader")
# macOS shows its camera-permission box during the first open and waits for the user.
PROBE_TIMEOUT_S = 40.0 if sys.platform == "darwin" else 8.0
CALIB_READ_TIMEOUT_S = 45.0  # LeRobot's import alone takes ~10 s on a Jetson Orin
DETECT_TIMEOUT_S = 40.0 if sys.platform == "darwin" else 20.0  # one camera, all its modes
PORT_RETURN_TIMEOUT_S = 3.0  # USB-serial re-enumeration on macOS/Linux/Windows
PORT_REMOVE_TIMEOUT_S = 1.5  # brief wait if the user clicks before the OS drops the port
PORT_BY_ID_TIMEOUT_S = 1.0  # Linux udev recreating /dev/serial/by-id/* after /dev/ttyACM*
PORT_POLL_S = 0.15
INDEX_SCAN = 6  # macOS and Windows have no camera list: indexes 0..5 are tried
MAX_MISSES = 3  # this many unopenable indexes in a row end the search
PROBE_FRAMES = 8  # let auto exposure settle; the last frame is shown
SETUP_MESSAGE = "Setup mode: no arm is connected. Finish setup, then connect the arms."


class WizardError(Exception):
    """A refusal the user can act on. Its text is shown in the panel."""


def _port_json(port: SerialPort) -> dict[str, Any]:
    return {
        "device": port.device,
        "serial": port.serial_number,
        "description": port.description,
    }


def _open_and_read(draft: camerasetup.CameraDraft) -> tuple[bytes, dict[str, Any]]:
    """Open one camera, read a frame, close it. Returns ``(jpeg, facts)``.

    Runs on the main thread of a child process (see :func:`probe_camera`): OpenCV can only ask
    macOS for camera permission from a process's main thread, and a camera that hangs can then
    be killed instead of leaking a thread.
    """
    import cv2  # a missing OpenCV is reported to the user, not a crash

    from armlab.preview import encode_jpeg

    source: int | str = int(draft.path) if camerasetup.is_index(draft.path) else draft.path
    cap = cv2.VideoCapture(source)
    try:
        if not cap.isOpened():
            raise WizardError(
                f"camera {draft.path!r} did not open. Is it plugged in, and not used by another "
                "program? If macOS or Windows showed a camera permission box, allow it and press "
                "Preview again (the first press only asks for permission)."
            )
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, draft.width)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, draft.height)
        cap.set(cv2.CAP_PROP_FPS, draft.fps)
        frame = None
        started = time.perf_counter()
        count = 0
        for _ in range(PROBE_FRAMES):
            ok, got = cap.read()
            if ok and got is not None:
                frame, count = got, count + 1
        elapsed = time.perf_counter() - started
        if frame is None:
            raise WizardError(f"camera {draft.path!r} opened but gave no picture")
        height, width = frame.shape[:2]
        jpeg = encode_jpeg(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB), width=640, quality=70)
        return jpeg, {
            "width": int(width),
            "height": int(height),
            "fps": round(count / elapsed, 1) if elapsed > 0 else None,
            "requested": {"width": draft.width, "height": draft.height, "fps": draft.fps},
        }
    finally:
        cap.release()


def probe_camera(draft: camerasetup.CameraDraft) -> tuple[bytes, dict[str, Any]]:
    """The only place setup mode opens a camera: one frame, in a child process."""
    request = json.dumps(
        {"path": draft.path, "width": draft.width, "height": draft.height, "fps": draft.fps}
    )
    try:
        done = subprocess.run(
            [*oscompat.module_command("armlab.setupmode"), "--probe", request],
            capture_output=True,
            text=True,
            timeout=PROBE_TIMEOUT_S - 1,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired:
        raise WizardError(
            f"camera {draft.path!r} did not answer in {PROBE_TIMEOUT_S - 1:.0f} s. "
            "If a permission box is waiting for you, allow it and press Preview again."
        ) from None
    # The answer is the last line: OpenCV may print its own notes before it.
    last = done.stdout.strip().splitlines()[-1:] or [""]
    try:
        reply = json.loads(last[0])
    except ValueError:
        detail = (done.stderr or done.stdout).strip().splitlines()[-1:] or ["no answer"]
        raise WizardError(f"camera {draft.path!r} failed: {detail[0][:200]}") from None
    if "error" in reply:
        raise WizardError(str(reply["error"]))
    return base64.b64decode(reply["jpeg"]), reply["facts"]


def _probe_main(argv: list[str]) -> int:
    """``python -m armlab.setupmode --probe '{json}'``: print one JSON line, never a traceback."""
    try:
        body = json.loads(argv[0])
        draft = camerasetup.check_draft(
            camerasetup.CameraDraft(
                "probe", body["path"], body["width"], body["height"], body["fps"]
            )
        )
        jpeg, facts = _open_and_read(draft)
        out: dict[str, Any] = {"jpeg": base64.b64encode(jpeg).decode(), "facts": facts}
    except WizardError as exc:
        out = {"error": str(exc)}
    except ImportError:
        out = {"error": "OpenCV is not installed, so a camera cannot be previewed"}
    except Exception as exc:
        out = {"error": f"camera failed: {type(exc).__name__}: {exc}"}
    print(json.dumps(out))
    return 0


def _ids_in_device_files() -> dict[str, set[str]]:
    """Calibration ids the device files of this computer already name, per role."""
    import yaml

    used: dict[str, set[str]] = {"follower": set(), "leader": set()}
    for path in paths.devices_dir().glob("*.yaml"):
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except (OSError, UnicodeError, yaml.YAMLError):
            continue
        if not isinstance(data, dict):
            continue
        for role, key in (("follower", "robot"), ("leader", "teleop")):
            part = data.get(key)
            if isinstance(part, dict) and isinstance(part.get("id"), str):
                used[role].add(part["id"])
    return used


class SetupWorker:
    """The panel's view of a computer with no arm. It satisfies ``WorkerLike`` and does nothing.

    Every command is refused (there is nothing to move), and a stop or E-STOP is acknowledged
    because nothing is moving: the panel's safety buttons never see an error here.
    """

    def __init__(self, wizard: Wizard | None = None) -> None:
        self._host = platform.node()
        self._clients = 0
        self._wizard = wizard  # an emergency stop or a closed panel ends a running calibration

    def _done(self, result: Ack | ErrorMsg) -> concurrent.futures.Future[Ack | ErrorMsg]:
        fut: concurrent.futures.Future[Ack | ErrorMsg] = concurrent.futures.Future()
        fut.set_result(result)
        return fut

    def submit(self, cmd: Command) -> concurrent.futures.Future[Ack | ErrorMsg]:
        return self._done(
            ErrorMsg(
                id=cmd.id,
                cmd=cmd.type.value,
                code=ErrorCode.UNSUPPORTED,
                message="Setup mode has no arm. Finish setup, then connect the arms.",
            )
        )

    def request_stop(self, cmd_id: str) -> concurrent.futures.Future[Ack | ErrorMsg]:
        if self._wizard is not None:
            self._wizard.emergency("Stopped")
        return self._done(Ack(id=cmd_id, cmd="stop"))

    def request_estop(self, cmd_id: str) -> concurrent.futures.Future[Ack | ErrorMsg]:
        if self._wizard is not None:
            self._wizard.emergency("Emergency stop")
        return self._done(Ack(id=cmd_id, cmd="estop"))

    def snapshot(self) -> StatusSnapshot:
        return StatusSnapshot(
            state=State.DISCONNECTED,
            mode="setup",
            message=SETUP_MESSAGE,
            clients=self._clients,
            stops=(stops := self._wizard.stop_count() if self._wizard is not None else 0),
            person_stops=stops,
        )

    def set_clients(self, n: int) -> None:
        self._clients = n

    def client_gone(self) -> None:
        if self._wizard is not None:
            self._wizard.emergency("The panel with control closed")

    def datasets(self) -> list[dict]:
        return []

    def delete_dataset(self, name: str, dataset_id: str | None = None) -> Path:
        raise FileNotFoundError(name)

    def dataset_path(self, dataset_id: str) -> Path:
        raise FileNotFoundError(dataset_id)

    def job_params(self, kind: str, dataset: str | None, params: dict) -> dict:
        raise ValueError("setup mode has no datasets")

    def public_config(self) -> dict:
        return {
            "setup": True,
            "name": None,
            "host": self._host,
            "mock": bool(self._wizard and self._wizard.mock),
            "robot": {},
            "teleop": {},
            "cameras": {},
            "loop": {},
        }

    def camera_jpeg(self) -> bytes | None:
        return None

    def preview_latest(self) -> tuple[int, bytes] | None:
        return None

    def preview_active(self) -> bool:
        return False

    def live_pose(self) -> None:
        return None

    def preview_subscribe(self, callback: Callable[[], None]) -> Callable[[], None]:
        return lambda: None


class Wizard:
    """The state of one setup: which port is which arm, found by unplugging a cable."""

    def __init__(
        self,
        *,
        scan: Callable[[], tuple[SerialPort, ...]] | None = None,
        probe: Callable[[camerasetup.CameraDraft], tuple[bytes, dict[str, Any]]] = probe_camera,
        camera_list: Callable[[], list[str]] | None = None,
        on_step: Callable[[str, str], None] | None = None,
        detect: Callable[[str], dict[str, Any]] | None = None,
        read_motors: Callable[[str, str, str | None], calibcheck.Calibration] | None = None,
        calib_bus: Callable[[str, str, str | None], calibsession.CalibBus] | None = None,
        mock: bool = False,
        port_wait_s: float = PORT_RETURN_TIMEOUT_S,
        port_poll_s: float = PORT_POLL_S,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.id = secrets.token_hex(8)  # generations count from 0 again after a restart
        self._scan = scan or cli_setup._scan_ports
        self._probe = probe
        self._camera_list = camera_list or cli_setup.cameras
        self._on_step = on_step  # the mock bench moves its pretend cables here
        self._detect = detect or (lambda path: cameradetect.detect(path, DETECT_TIMEOUT_S))
        self._port_wait_s = max(0.0, float(port_wait_s))
        self._port_poll_s = max(0.001, float(port_poll_s))
        self._sleep = sleep
        self._identify_lock = threading.Lock()
        self._camera_lock = threading.Lock()
        self._probe_thread: threading.Thread | None = None
        self._release_failed = False
        self.mock = mock
        self._read_motors = read_motors or (
            lambda role, port, serial: calibcheck.read(role, port, serial, CALIB_READ_TIMEOUT_S)
        )
        self._bus_lock = threading.Lock()  # one serial port open at a time
        self._calib_bus = calib_bus or calibsession.LeRobotCalibBus
        self._session: calibsession.Session | None = None
        self._session_attempt: str | None = None
        self._calibration_lock = threading.RLock()
        self._last_session: calibsession.Session | None = None  # how the last one ended
        self._last_session_attempt: str | None = None
        self._cancelled_attempts: dict[str, None] = {}
        self._done_attempts: dict[str, None] = {}
        self._writing = threading.Lock()  # held while a file is written to the motors
        self._stop_lock = threading.Lock()
        self._stops: list[str] = []  # why, for each stop so far
        self._extra_dirs: list[Path] = []  # calibration roots the user added on the page
        self._matched: dict[str, dict[str, Path]] = {r: {} for r in ROLES}  # id -> matching file
        self._lock = threading.Lock()
        self._port_gen = 0
        self._before: tuple[SerialPort, ...] | None = None
        self._pending: str | None = None
        self._removed: dict[str, SerialPort] = {}
        self._roles: dict[str, SerialPort] = {}

    # ------------------------------------------------------------------ ports

    def state(self) -> dict[str, Any]:
        """What the page needs to draw itself: the ports, and which role has which."""
        with self._lock:
            return self._state_locked()

    def _state_locked(self) -> dict[str, Any]:
        ports = self._scan()
        return {
            "ports": [_port_json(p) for p in ports],
            "roles": {role: _port_json(p) for role, p in self._roles.items()},
            "pending": self._pending,
            "removed": {role: _port_json(p) for role, p in self._removed.items()},
        }

    def _port_gen_matches(self, gen: int) -> bool:
        with self._lock:
            return self._port_gen == gen

    def _wait_removed(self, before: tuple[SerialPort, ...], role: str, gen: int) -> SerialPort:
        """Scan for the unplugged port, waiting briefly if the OS has not dropped it yet."""
        deadline = time.monotonic() + min(self._port_wait_s, PORT_REMOVE_TIMEOUT_S)
        while True:
            ports = self._scan()
            delta = portsetup.unplug_delta(before, ports, key=serialports.port_key)
            if (
                len(delta.removed) == 0
                and not delta.added
                and time.monotonic() < deadline
                and self._port_gen_matches(gen)
            ):
                self._sleep(self._port_poll_s)
                continue
            return cli_setup._unplugged(before, role, ports)

    def _wait_returned(self, expected: SerialPort, role: str, gen: int) -> SerialPort:
        """Scan for the replugged port, waiting briefly for OS USB-serial enumeration."""
        deadline = time.monotonic() + self._port_wait_s
        want_by_id = expected.device.startswith(serialports.BY_ID_DIR + "/")
        by_id_deadline: float | None = None
        while True:
            ports = self._scan()
            match = portsetup.compare_identity(expected, ports, key=serialports.port_key)
            if match.status in ("match", "moved", "unverified") and match.port is not None:
                if want_by_id and not match.port.device.startswith(serialports.BY_ID_DIR + "/"):
                    if by_id_deadline is None:
                        by_id_deadline = min(deadline, time.monotonic() + PORT_BY_ID_TIMEOUT_S)
                    if time.monotonic() < by_id_deadline and self._port_gen_matches(gen):
                        self._sleep(self._port_poll_s)
                        continue
                return match.port
            retryable = match.status == "missing" or (
                match.status == "mismatch"
                and match.port is not None
                and match.port.serial_number is None
            )
            if retryable and time.monotonic() < deadline and self._port_gen_matches(gen):
                self._sleep(self._port_poll_s)
                continue
            return cli_setup._returned_port(expected, ports, role)

    def identify(self, role: str, step: str) -> dict[str, Any]:
        """One step of finding an arm's port: ``start``, ``removed`` (cable out), ``returned``.

        The page asks the user to pull one USB cable and plug it back; the port that vanished is
        that arm's. Nothing is opened.
        """
        if role not in ROLES:
            raise WizardError(f"unknown role {role!r}")
        if step not in ("start", "removed", "returned"):
            raise WizardError(f"unknown step {step!r}")
        if not self._identify_lock.acquire(blocking=False):
            raise WizardError("a port check is already running. Wait a moment.")
        try:
            if self._on_step is not None:
                self._on_step(role, step)
            try:
                if step == "start":
                    with self._lock:
                        before = self._scan()
                        if len(before) < 2:
                            raise WizardError(
                                f"found {len(before)} serial port(s). Plug in both arms' USB "
                                "cables (and power), then try again."
                            )
                        self._before, self._pending = before, role
                        self._removed.pop(role, None)
                        self._roles.pop(role, None)
                        self._port_gen += 1
                        return self._state_locked()
                if step == "removed":
                    with self._lock:
                        if self._before is None or self._pending != role:
                            raise WizardError("start finding this arm first")
                        before, gen = self._before, self._port_gen
                    removed = self._wait_removed(before, role, gen)
                    with self._lock:
                        if self._port_gen != gen or self._pending != role:
                            raise WizardError("port setup changed; try again")
                        self._removed[role] = removed
                        return self._state_locked()
                # step == "returned"
                with self._lock:
                    if role not in self._removed:
                        raise WizardError("unplug the cable first")
                    expected, gen = self._removed[role], self._port_gen
                port = self._wait_returned(expected, role, gen)
                with self._lock:
                    if self._port_gen != gen or role not in self._removed:
                        raise WizardError("port setup changed; try again")
                    other = self._roles.get(ROLES[1 - ROLES.index(role)])
                    if other is not None and serialports.port_key(
                        other.device
                    ) == serialports.port_key(port.device):
                        raise WizardError("the follower and the leader cannot share a port")
                    self._roles[role] = port
                    self._removed.pop(role)
                    self._before = self._pending = None
                    self._port_gen += 1
                    return self._state_locked()
            except cli_setup.SetupError as exc:
                raise WizardError(str(exc)) from exc
        finally:
            self._identify_lock.release()

    def choose(self, follower: str, leader: str) -> dict[str, Any]:
        """Pick both ports from the list (no cable pulling). They must be listed right now."""
        with self._lock:
            ports = self._scan()
            try:
                f_serial, l_serial = cli_setup._validate_roles(follower, leader, ports)
            except cli_setup.SetupError as exc:
                raise WizardError(str(exc)) from exc
            by_key = {serialports.port_key(p.device): p for p in ports}
            for device in (follower, leader):
                if serialports.port_key(device) not in by_key:
                    raise WizardError(f"{device} is not listed. Plug it in, then refresh.")
            self._roles = {
                "follower": SerialPort(follower, f_serial, ""),
                "leader": SerialPort(leader, l_serial, ""),
            }
            self._removed.clear()
            self._before = self._pending = None
            self._port_gen += 1
            return self._state_locked()

    def reset_ports(self) -> dict[str, Any]:
        with self._lock:
            self._before = self._pending = None
            self._removed.clear()
            self._roles.clear()
            self._port_gen += 1
            return self._state_locked()

    # ------------------------------------------------------------------ cameras

    def cameras(self) -> dict[str, Any]:
        found = self._camera_list()
        return {
            "found": found,
            "listed": bool(found),
            "hint": None
            if found
            else "No camera list on this computer: use an index such as 0, 1, 2.",
            "defaults": {"width": 640, "height": 480, "fps": 30},
            "max": camerasetup.MAX_CAMERAS,
        }

    def find_cameras(self) -> dict[str, Any]:
        """Open every camera this computer has, one after the other, and measure what each one
        really delivers. The answer is ready to save: a name, a path, a size and a rate that were
        seen, not typed. This opens cameras, so it runs only when the user asks."""
        if not self._camera_lock.acquire(blocking=False):
            raise WizardError("a camera search is already running. Wait a moment.")
        try:
            if self._probe_thread is not None and self._probe_thread.is_alive():
                raise WizardError("another preview is still running. Wait a moment.")
            candidates = self._camera_list() or (
                [] if sys.platform.startswith("linux") else [str(i) for i in range(INDEX_SCAN)]
            )
            found: list[dict[str, Any]] = []
            errors: list[str] = []
            misses = 0
            for path in candidates:
                if len(found) >= camerasetup.MAX_CAMERAS:
                    break
                try:
                    reply = self._detect(path)
                    mode = reply.get("chosen") or cameradetect.choose_mode(reply["modes"])
                    if mode is None:
                        raise cameradetect.DetectError(f"camera {path!r} gave no picture")
                except (cameradetect.DetectError, WizardError) as exc:
                    errors.append(str(exc))
                    misses += 1
                    if misses >= MAX_MISSES:
                        break
                    continue
                misses = 0
                found.append(
                    {
                        "path": path,
                        "name": camerasetup.DEFAULT_NAME
                        if not found
                        else f"camera{len(found) + 1}",
                        "image": "data:image/jpeg;base64," + reply["jpeg"],
                        **mode,
                        "modes": reply["modes"],
                        "label": reply.get("label"),
                        "default_fourcc": reply.get("default_fourcc"),
                        # LeRobot opened it in this mode as a recording will (None: not checked)
                        "lerobot": reply.get("lerobot") or {"ok": None, "error": None},
                    }
                )
            return {"found": found, "errors": errors[:3], "searched": len(candidates)}
        finally:
            self._camera_lock.release()

    def preview(self, body: dict[str, Any]) -> dict[str, Any]:
        """One frame from one camera, as a data URL, plus what the camera really gave."""
        try:
            draft = camerasetup.check_draft(self._draft(body, "preview"))
        except camerasetup.CameraSetupError as exc:
            raise WizardError(str(exc)) from exc
        if not self._camera_lock.acquire(blocking=False):
            raise WizardError("another preview is running. Wait a moment.")
        try:
            if self._probe_thread is not None and self._probe_thread.is_alive():
                raise WizardError("another preview is still running. Wait a moment.")
            box: dict[str, Any] = {}

            def run() -> None:
                try:
                    box["ok"] = self._probe(draft)
                except BaseException as exc:  # reported below, never lost in a thread
                    box["error"] = exc

            thread = threading.Thread(target=run, name="armlab-probe", daemon=True)
            self._probe_thread = thread
            thread.start()
            thread.join(PROBE_TIMEOUT_S)
            if thread.is_alive():
                # An opening camera cannot be cancelled; the thread ends when the driver gives up.
                raise WizardError(
                    f"camera {draft.path!r} did not answer in {PROBE_TIMEOUT_S:.0f} s"
                )
        finally:
            self._camera_lock.release()
        if "error" in box:
            exc = box["error"]
            if isinstance(exc, WizardError):
                raise exc
            if isinstance(exc, ImportError):
                raise WizardError("OpenCV is not installed, so a camera cannot be previewed")
            log.warning("camera preview failed: %s: %s", type(exc).__name__, exc)
            raise WizardError(f"camera {draft.path!r} failed: {type(exc).__name__}: {exc}")
        jpeg, facts = box["ok"]
        return {"image": "data:image/jpeg;base64," + base64.b64encode(jpeg).decode(), **facts}

    @staticmethod
    def _draft(body: dict[str, Any], default_name: str) -> camerasetup.CameraDraft:
        name = body.get("name") or default_name
        path = body.get("path", "")
        width, height, fps = body.get("width", 640), body.get("height", 480), body.get("fps", 30)
        if not isinstance(name, str) or not isinstance(path, str):
            raise WizardError("a camera's name and path must be text")
        for label, value in (("width", width), ("height", height), ("frames per second", fps)):
            if isinstance(value, bool) or not isinstance(value, int):
                raise WizardError(f"a camera's {label} must be a whole number")
        fourcc = body.get("fourcc") or None
        if fourcc is not None and not isinstance(fourcc, str):
            raise WizardError("a camera's pixel format must be text such as MJPG")
        path = camerasetup.normalise_path(path)
        return camerasetup.CameraDraft(name, path, width, height, fps, fourcc)

    # ------------------------------------------------------------------ calibration, save

    def calibration(self, calib_dir: str | None = None) -> dict[str, Any]:
        """The calibration files on this computer, the likeliest first (see
        :mod:`armlab.calibfiles` for where they are looked for). Calibrating itself stays in
        the terminal.

        Alphabetical order once offered an old ``leader`` file before the ``my_leader`` one the
        arm really used. So an id another device file of this computer already uses comes first,
        then the newest file. Reading the arm (:meth:`check_calibration`) settles it."""
        used = _ids_in_device_files()
        out: dict[str, Any] = {"dir": str(calibfiles.lerobot_root()), "extra": []}
        out["extra"] = [str(p) for p in self._extra_dirs]
        for role in ROLES:
            files = calibfiles.find(role, self._extra_dirs)

            def rank(f: calibfiles.Found, role=role) -> tuple[bool, bool, float]:
                try:
                    mtime = f.path.stat().st_mtime
                except OSError:
                    mtime = 0.0
                return (f.id not in used[role], f.legacy, -mtime)

            ids: list[str] = []
            for f in sorted(files, key=rank):
                if f.id not in ids:
                    ids.append(f.id)
            out[role] = ids
            out[f"{role}_in_use"] = [i for i in ids if i in used[role]]
        return out

    def add_calibration_dir(self, folder: str) -> dict[str, Any]:
        """Also look for calibration files under ``folder`` (a calibration root, the folder that
        holds ``robots/`` and ``teleoperators/``, or one of those sub-folders' parents)."""
        if not isinstance(folder, str) or not folder.strip():
            raise WizardError("type a folder")
        path = Path(folder.strip()).expanduser()
        if not path.is_dir():
            raise WizardError(f"{path} is not a folder on this computer")
        # Accept the folder that holds the json files too: climb to its calibration root.
        for kind, sub in (*calibfiles.CURRENT.values(), *calibfiles.LEGACY.values()):
            if path.name == sub and path.parent.name == kind:
                path = path.parent.parent
                break
        if path not in self._extra_dirs:
            self._extra_dirs.append(path)
        return self.calibration()

    def check_calibration(self, role: str, calib_dir: str | None = None) -> dict[str, Any]:
        """Read ``role``'s calibration from its motors and say which file holds the same values.

        Opens the arm's serial port and only reads (see :mod:`armlab.calibcheck`). Every file on
        this computer is compared, wherever it is (:mod:`armlab.calibfiles`). The matching file is
        the one Connect will accept; one outside LeRobot's current folder is copied there on
        save. No file matching means the arm was calibrated with a file that is not here, or
        never."""
        if role not in ROLES:
            raise WizardError(f"unknown arm {role!r}")
        with self._lock:
            port = self._roles.get(role)
        if port is None:
            raise WizardError(f"find the {role}'s port first")
        if self._release_failed or (
            self._last_session is not None and not self._last_session.released()
        ):
            raise WizardError("the previous calibration bus has not been released")
        if not self._bus_lock.acquire(blocking=False):
            raise WizardError("an arm is in use already (a reading or a calibration)")
        try:
            motors = self._read_motors(role, port.device, port.serial_number)
        except calibcheck.CalibCheckError as exc:
            raise WizardError(str(exc)) from exc
        finally:
            self._bus_lock.release()
        extra = [Path(calib_dir).expanduser()] if calib_dir else []
        root = calibfiles.lerobot_root()
        found = calibfiles.find(role, self._extra_dirs + extra)
        files = calibcheck.compare_files(
            motors,
            [
                (
                    f.path,
                    {
                        "where": str(f.path.parent),
                        "source": f.source,
                        "legacy": f.legacy,
                        # LeRobot will read it from there as it is (else it is copied on save)
                        "in_place": f.path == calibfiles.current_path(root, role, f.id),
                    },
                )
                for f in found
            ],
        )
        matched: dict[str, Path] = {}
        for f in files:
            if f["match"] and f["id"] not in matched:
                matched[f["id"]] = Path(f["path"])
        self._matched[role] = matched
        return {"role": role, "files": files, "matches": list(matched), "joints": len(motors)}

    def _calibration_file(self, role: str, calib_id: str) -> Path | None:
        calib_id = calib_id.strip()
        if not calib_id or role not in ROLES:
            return None
        matched = self._matched[role].get(calib_id)
        if matched is not None and matched.is_file():
            return matched
        for found in calibfiles.find(role, self._extra_dirs):
            if found.id == calib_id and found.path.is_file():
                return found.path
        return None

    def calibration_span(self, follower_id: str, leader_id: str) -> dict[str, Any]:
        """Compare the two selected calibration files' joint spans; advisory warnings only."""
        f_path = self._calibration_file("follower", follower_id)
        l_path = self._calibration_file("leader", leader_id)
        if f_path is None or l_path is None:
            return {"warnings": []}
        diffs = calibcheck.span_differences_from_files(f_path, l_path)
        return {
            "warnings": [
                {"joint": d.joint, "narrower": d.narrower, "message": d.message} for d in diffs
            ]
        }

    @staticmethod
    def _device_calibration_root(name: str) -> Path | None:
        """The ``calibration_dir`` of an existing device file, or None."""
        import yaml

        try:
            data = yaml.safe_load((paths.devices_dir() / f"{name}.yaml").read_text("utf-8"))
        except (OSError, UnicodeError, yaml.YAMLError):
            return None
        own = data.get("calibration_dir") if isinstance(data, dict) else None
        return Path(own).expanduser() if isinstance(own, str) and own.strip() else None

    def _bring_calibration(
        self, role: str, calib_id: str, root: Path, device_root: Path | None = None
    ) -> str | None:
        """Copy the file the motors matched to where LeRobot 0.4+ reads it, if it is not there.

        ``device_root``: the calibration folder of the device being updated. A match already in
        place there needs no copy (the update keeps that folder)."""
        source = self._matched[role].get(calib_id)
        if source is None:
            return None
        if device_root is not None and source == calibfiles.current_path(
            device_root, role, calib_id
        ):
            return None
        try:
            copied = calibfiles.bring_to(source, root, role, calib_id)
        except calibfiles.CopyConflict as exc:
            raise WizardError(str(exc)) from exc
        except OSError as exc:
            raise WizardError(f"could not copy {source}: {exc}") from exc
        if copied:
            log.info("calibration %s copied from %s to %s", calib_id, source, copied)
        return str(copied) if copied else None

    # ------------------------------------------------------------------ calibrate in the page

    def _arm(self, role: str) -> SerialPort:
        if role not in ROLES:
            raise WizardError(f"unknown arm {role!r}")
        with self._lock:
            port = self._roles.get(role)
        if port is None:
            raise WizardError(f"find the {role}'s port first")
        return port

    def prepare_update(self, device: DeviceConfig) -> None:
        """Preselect the current arms when the same adapters can still be found."""
        ports = self._scan()
        for role, arm in (("follower", device.robot), ("leader", device.teleop)):
            stored = SerialPort(arm.port, arm.usb_serial, "")
            match = portsetup.compare_identity(stored, ports, key=serialports.port_key)
            if match.status in ("match", "moved", "unverified") and match.port is not None:
                self._roles[role] = match.port

    def switch_refusal(self, *, allow_calibration: bool = False) -> str | None:
        """The runtime has stopped admitting setup calls before checking release."""
        if self._identify_lock.locked():
            return "A port check is still running. Wait before leaving setup."
        if self._camera_lock.locked() or (
            self._probe_thread is not None and self._probe_thread.is_alive()
        ):
            return "A camera operation is still running. Wait before leaving setup."
        if not allow_calibration and (self._bus_lock.locked() or self._session is not None):
            return "Finish or cancel calibration before leaving setup."
        if self._release_failed or (
            self._last_session is not None and not self._last_session.released()
        ):
            return "The calibration bus has not been released."
        return None

    @staticmethod
    def _norm_attempt(attempt: str | None) -> str | None:
        return attempt.strip() if isinstance(attempt, str) and attempt.strip() else None

    @staticmethod
    def _record_attempt(store: dict[str, None], attempt: str) -> None:
        store[attempt] = None
        while len(store) > 256:
            store.pop(next(iter(store)))

    def stop_count(self) -> int:
        """How often Stop or E-STOP was pressed, or the panel with control closed."""
        with self._stop_lock:
            return len(self._stops)

    def calibrate_start(
        self, role: str, attempt: str | None = None, stops: int | None = None
    ) -> dict[str, Any]:
        """Open ``role``'s bus for a calibration: torque off (the follower goes limp).
        ``stops``: the count the panel knew when the person pressed. A request that was still on
        its way when a stop was confirmed finds another one, and must not touch the arm."""
        key = self._norm_attempt(attempt)
        with self._calibration_lock:
            # A stop counts first and then waits for this lock: it is seen here, or it ends the
            # session that begins here.
            known = self.stop_count() if stops is None else stops

            def go_on() -> None:
                if self.stop_count() != known:
                    raise WizardError("A stop came first: the calibration did not begin.")

            try:
                go_on()
            except WizardError:
                if key is not None:
                    self._record_attempt(self._cancelled_attempts, key)
                raise
            if key is not None:
                if key in self._cancelled_attempts:
                    raise WizardError("this calibration start was cancelled")
                if key in self._done_attempts or self._session_attempt == key:
                    raise WizardError("this calibration start was already used")
            try:
                port = self._arm(role)
                if self._release_failed or (
                    self._last_session is not None and not self._last_session.released()
                ):
                    raise WizardError("the previous calibration bus has not been released")
                if not self._bus_lock.acquire(blocking=False):
                    raise WizardError("an arm is in use already (a reading or a calibration)")
                try:
                    session = calibsession.Session(
                        role, self._calib_bus(role, port.device, port.serial_number)
                    )
                except Exception:
                    self._bus_lock.release()
                    raise
                self._session = session
                self._session_attempt = key
                try:
                    session.start(go_on)
                except calibsession.CalibrationError as exc:
                    self._end_session()
                    raise WizardError(str(exc)) from exc
            except Exception:
                if key is not None and self._session is None:
                    self._record_attempt(self._done_attempts, key)
                raise
            status = session.status()
            if key is not None:
                status = {**status, "attempt": key}
            return status

    def _current(self) -> calibsession.Session:
        if self._session is None:
            raise WizardError("no calibration is running")
        return self._session

    def _step(self, call: Callable[[], Any]) -> dict[str, Any]:
        session, attempt = self._current(), self._session_attempt
        try:
            call()
        except calibsession.CalibrationError as exc:
            if session.state in ("error", "saved", "cancelled"):
                self._end_session()
            raise WizardError(str(exc)) from exc
        if session.state in ("error", "saved", "cancelled"):
            self._end_session()
        return {**session.status(), **({"attempt": attempt} if attempt else {})}

    def _of(self, attempt: str | None) -> calibsession.Session:
        """The running calibration. A late step of one that was stopped must not reach the next."""
        session, key = self._current(), self._norm_attempt(attempt)
        if key is not None and key != self._session_attempt:
            raise WizardError("this step belongs to another calibration, which is over")
        return session

    def calibrate_home(self, attempt: str | None = None) -> dict[str, Any]:
        with self._calibration_lock:
            return self._step(self._of(attempt).home)

    def calibrate_finish(self, attempt: str | None = None) -> dict[str, Any]:
        with self._calibration_lock:
            return self._step(self._of(attempt).finish)

    def calibrate_save(
        self, calib_id: str, overwrite: bool = False, attempt: str | None = None
    ) -> dict[str, Any]:
        with self._calibration_lock:
            root = calibfiles.lerobot_root()
            session = self._of(attempt)
            out = self._step(lambda: session.save(root, calib_id, overwrite=overwrite))
            self._matched[session.role] = {
                calib_id: calibfiles.current_path(root, session.role, calib_id)
            }
            return out

    def calibrate_status(
        self, attempt: str | None = None, stops: int | None = None
    ) -> dict[str, Any]:
        """The running calibration, else how the last one ended (an emergency stop ends it from
        another request: the page must learn that it was cancelled, and why). ``attempt`` with
        its ``stops``: whether that start can still run."""
        key = self._norm_attempt(attempt)
        with self._calibration_lock:
            session = self._session or self._last_session
            if session is None:
                status: dict[str, Any] = {"state": "idle"}
            else:
                status = session.status()
                owner = (
                    self._session_attempt
                    if self._session is not None
                    else self._last_session_attempt
                )
                if owner is not None:
                    status["attempt"] = owner
                if session.state in ("error", "saved", "cancelled"):
                    self._end_session()
            if key is not None:
                running = self._session is not None and self._session_attempt == key
                status["attempt_done"] = not running and (
                    key in self._cancelled_attempts
                    or key in self._done_attempts
                    or (stops is not None and stops != self.stop_count())
                )
            return status

    def calibrate_cancel(
        self, reason: str = "Cancelled", attempt: str | None = None
    ) -> dict[str, Any]:
        key = self._norm_attempt(attempt)
        with self._calibration_lock:
            if key is not None:
                self._record_attempt(self._cancelled_attempts, key)
            session = self._session
            if session is None:
                return (
                    {"state": "idle", "attempt_done": True}
                    if key is not None
                    else {"state": "idle"}
                )
            session.cancel(reason)
            self._end_session()
            status = session.status()
            if self._last_session_attempt is not None:
                status["attempt"] = self._last_session_attempt
            if key is not None:
                status["attempt_done"] = True
            return status

    def _end_session(self) -> None:
        session, self._session = self._session, None
        attempt, self._session_attempt = self._session_attempt, None
        if session is not None:
            session.close()
            if self._bus_lock.locked():
                self._bus_lock.release()
            self._last_session = session
            self._last_session_attempt = attempt
            if attempt is not None:
                self._record_attempt(self._done_attempts, attempt)

    def emergency(self, reason: str) -> None:
        """An emergency stop or a closed panel: end a running calibration (port closed, no file
        changed). The follower's torque is already off while it calibrates. Returns when nothing
        touches an arm any more."""
        with self._stop_lock:
            self._stops.append(reason)
        with self._calibration_lock:
            if self._session is not None:
                log.warning("calibration stopped: %s", reason)
                self.calibrate_cancel(reason)
        with self._writing:  # it ends at its next step; covers open through close
            pass

    def _file_to_write(self, role: str, calib_id: str, path: str | None) -> Path:
        """The file at ``path``, one of the list; without it the only one of that name. Folders
        can hold files of one name with other values: which one is meant is never guessed."""
        known = [f.path for f in calibfiles.find(role, self._extra_dirs) if f.id == calib_id]
        if path is not None:
            known = [one for one in known if str(one) == path]
        if not known:
            raise WizardError(f"no calibration file called {calib_id!r}")
        try:
            differ = len({one.read_bytes() for one in known}) > 1
        except OSError as exc:
            raise WizardError(f"a file called {calib_id!r} cannot be read: {exc}") from exc
        if differ:
            raise WizardError(
                f"more than one calibration file is called {calib_id!r}, with other values: "
                "reload the page, read the arm and choose one"
            )
        return known[0]

    def write_calibration_file(
        self,
        role: str,
        calib_id: str,
        path: str | None = None,
        sha256: str | None = None,
        stops: int | None = None,
    ) -> dict[str, Any]:
        """K3a, "Write <id> to the motors": the file's values go to the motors and are read back.
        The follower goes limp while its torque is off. ``stops`` as in :meth:`calibrate_start`."""
        known = self.stop_count() if stops is None else stops

        def go_on() -> None:
            with self._stop_lock:
                if len(self._stops) != known:
                    why = self._stops[-1] if self._stops else "Stopped"
                    raise WizardError(f"{why}: {calib_id} was not written to the {role}")

        go_on()
        port = self._arm(role)
        source = self._file_to_write(role, calib_id, path)
        want_sha = sha256.strip().lower() if isinstance(sha256, str) and sha256.strip() else None
        try:
            raw = Path(source).read_bytes()
            if want_sha is not None and hashlib.sha256(raw).hexdigest() != want_sha:
                raise WizardError(
                    f"{source} changed after it was read: read the arm again before writing it."
                )
            data = json.loads(raw.decode("utf-8"))
            calibcheck.load_bytes(raw)  # every joint has its fields
            calibration = {
                j: {
                    k: int(v[k])
                    for k in ("id", "drive_mode", "homing_offset", "range_min", "range_max")
                }
                for j, v in data.items()
            }
        except WizardError:
            raise
        except (OSError, UnicodeError, ValueError, KeyError, TypeError) as exc:
            raise WizardError(f"{source} is not a calibration file: {exc}") from exc
        if self._release_failed or (
            self._last_session is not None and not self._last_session.released()
        ):
            raise WizardError("the previous calibration bus has not been released")
        if not self._bus_lock.acquire(blocking=False):
            raise WizardError("an arm is in use already (a reading or a calibration)")
        bus = None
        self._writing.acquire()
        try:
            go_on()
            bus = self._calib_bus(role, port.device, port.serial_number)
            bus.open()
            calibsession.write_to_motors(bus, calibration, role, go_on)
        except WizardError:
            raise
        except calibsession.CalibrationError as exc:
            raise WizardError(str(exc)) from exc
        except Exception as exc:
            raise WizardError(f"writing to the {role} arm failed: {exc}") from exc
        finally:
            try:
                if bus is not None:
                    bus.close()
            except Exception as exc:
                self._release_failed = True
                raise WizardError(f"could not close the calibration bus: {exc}") from exc
            finally:
                self._writing.release()
                self._bus_lock.release()
        self._matched[role] = {calib_id: Path(source)}
        log.warning("%s: calibration %s written to the motors from %s", role, calib_id, source)
        return {"role": role, "id": calib_id, "written": True, "matches": [calib_id]}

    def devices(self) -> dict[str, Any]:
        """This computer's device files, for "update an existing device". One with an arm on a port
        (or USB serial) found here is marked: it is most likely the one to update."""
        import yaml

        with self._lock:
            roles = dict(self._roles)
        found_keys = {serialports.port_key(p.device) for p in roles.values()}
        found_serials = {p.serial_number for p in roles.values() if p.serial_number}
        out = []
        for entry in paths.list_devices():
            if entry.builtin:
                continue
            try:
                data = yaml.safe_load(entry.path.read_text(encoding="utf-8")) or {}
                arms = [data.get("robot") or {}, data.get("teleop") or {}]
                ports = [str(a.get("port", "")) for a in arms]
                serials = [str(a.get("usb_serial")) for a in arms if a.get("usb_serial")]
                mock = any(a.get("type") == "mock" for a in arms)
            except Exception:  # an unreadable file is listed, but not offered for update
                out.append({"name": entry.name, "valid": False, "same_arms": False})
                continue
            # One arm in common is enough: a replugged or replaced cable changes only one.
            same = bool(found_keys & {serialports.port_key(p) for p in ports}) or bool(
                found_serials & set(serials)
            )
            out.append(
                {
                    "name": entry.name,
                    "valid": mock == self.mock,
                    "same_arms": same,
                    "ids": [str(a.get("id", "")) for a in arms],
                    "cameras": sorted((data.get("cameras") or {}).keys()),
                }
            )
        out.sort(key=lambda d: (not d["same_arms"], d["name"]))
        return {"devices": out, "default": paths.default_device_name_or_none()}

    def save(self, body: dict[str, Any]) -> dict[str, Any]:
        """Write the device file from what was found. An existing device is never replaced."""
        with self._lock:
            roles = dict(self._roles)
            ports = self._scan()
        if set(roles) != set(ROLES):
            raise WizardError("find both arm ports first")
        for role, port in roles.items():  # the ports must still be what was identified
            match = portsetup.compare_identity(port, ports, key=serialports.port_key)
            if match.status == "missing" or match.status in ("mismatch", "ambiguous"):
                raise WizardError(f"the {role} port changed during setup. Find it again.")
        try:
            name = str(body.get("name", ""))
            f_id, l_id = str(body.get("follower_id", "")), str(body.get("leader_id", ""))
            if not f_id.strip() or not l_id.strip():
                raise WizardError("choose a calibration id for both arms")
            cameras = body.get("cameras") or []
            if not isinstance(cameras, list) or any(not isinstance(c, dict) for c in cameras):
                raise WizardError("cameras must be a list of objects")
            drafts = [self._draft(c, f"camera{i}") for i, c in enumerate(cameras)]
            folder = (
                Path(body["calibration_dir"]).expanduser()
                if body.get("calibration_dir")
                else cli_setup.default_calibration_dir()
            )
            follower = (roles["follower"].device, f_id.strip())
            leader = (roles["leader"].device, l_id.strip())
            # A matched file found elsewhere (an old LeRobot folder, another device's folder)
            # is copied to where LeRobot reads it; nothing else in the folder changes.
            device_root = self._device_calibration_root(name) if body.get("update") else None
            copied = [
                c
                for role, calib_id in (("follower", follower[1]), ("leader", leader[1]))
                if (c := self._bring_calibration(role, calib_id, folder, device_root))
            ]
            if body.get("update"):
                # Update an existing device: only ports, ids and cameras change, a backup stays.
                path, backup, changed = cli_setup.update_device_file(
                    name, follower, leader, folder, drafts, scan=self._scan, mock=self.mock
                )
                log.info("device file updated: %s (%s)", path, ", ".join(changed) or "no change")
                return {
                    "ok": True,
                    "name": name,
                    "path": str(path),
                    "backup": str(backup) if backup else None,
                    "changed": changed,
                    "copied": copied,
                    "next": f"armlab open --local {name}",
                }
            if (paths.devices_dir() / f"{name}.yaml").exists():
                raise WizardError(
                    f"A device called {name!r} already exists. Update it, or choose another name."
                )
            path = cli_setup.write_device_file(
                name,
                follower,
                leader,
                folder,
                drafts,
                force=False,
                mock=self.mock,
                scan=self._scan,
            )
        except cli_setup.SetupError as exc:
            raise WizardError(str(exc)) from exc
        log.info("device file written: %s", path)
        return {
            "ok": True,
            "name": name,
            "path": str(path),
            "backup": None,
            "changed": None,
            "copied": copied,
            "next": f"armlab open --local {name}",
        }


class MockBench:
    """Pretend USB ports and cameras, so the wizard can be tried without hardware.

    ``armlab setup --web --mock``: pulling "the follower's cable" removes one fake port, putting
    it back returns it. Nothing real is listed, opened or written outside the config folder.
    """

    PORTS = (
        SerialPort("/dev/mock-follower", "MOCK-F-0001", "Mock motor bus (follower)"),
        SerialPort("/dev/mock-leader", "MOCK-L-0002", "Mock motor bus (leader)"),
        SerialPort("/dev/mock-other", "MOCK-X-0003", "Mock USB serial adapter"),
    )
    CAMERAS = ("/dev/v4l/by-id/mock-front-video-index0", "/dev/v4l/by-id/mock-wrist-video-index0")

    def __init__(self) -> None:
        self.unplugged: str | None = None
        self.written: dict[str, calibcheck.Calibration] = {}  # what the page wrote to the motors

    def scan(self) -> tuple[SerialPort, ...]:
        return tuple(p for p in self.PORTS if p.device != self.unplugged)

    def on_step(self, role: str, step: str) -> None:
        if step == "removed":
            self.unplugged = f"/dev/mock-{role}"
        elif step in ("returned", "start"):
            self.unplugged = None

    def camera_list(self) -> list[str]:
        return list(self.CAMERAS)

    def detect(self, path: str) -> dict[str, Any]:
        """What the pretend cameras deliver: the front one as asked, the wrist one dropping
        frames, so the search has to look for a mode it really does."""
        if "missing" in path:
            raise cameradetect.DetectError(f"camera {path!r} did not open (mock).")
        jpeg, _ = self.probe(camerasetup.CameraDraft("probe", path, 640, 480, 30))
        if "wrist" in path:  # slow in its own format, 30 fps only as MJPG
            modes = [
                {"asked": [640, 480, 30], "fourcc": None, "width": 640, "height": 480, "fps": 14.8},
                {"asked": [640, 480, 30], "fourcc": "MJPG", "width": 640, "height": 480, "fps": 30},
            ]
            label, check = "Mock wrist camera", {"ok": True, "error": None}
        elif "side" in path:  # LeRobot refuses the mode the measurement settled on
            modes = [
                {"asked": [640, 480, 30], "fourcc": None, "width": 640, "height": 480, "fps": 30}
            ]
            label = "Mock side camera"
            check = {"ok": False, "error": "RuntimeError: failed to set fps=30 (actual_fps=25.0)."}
        else:
            modes = [
                {"asked": [640, 480, 30], "fourcc": None, "width": 640, "height": 480, "fps": 29.9}
            ]
            label, check = "Mock front camera", {"ok": True, "error": None}
        return {
            "jpeg": base64.b64encode(jpeg).decode(),
            "modes": modes,
            "chosen": cameradetect.choose_mode(modes),
            "default_fourcc": "YUYV",
            "label": label,
            "lerobot": check,
        }

    def probe(self, draft: camerasetup.CameraDraft) -> tuple[bytes, dict[str, Any]]:
        import numpy as np

        from armlab.preview import encode_jpeg

        if "missing" in draft.path:
            raise WizardError(f"camera {draft.path!r} did not open (mock).")
        h, w = min(draft.height, 240), min(draft.width, 320)
        y, x = np.mgrid[0:h, 0:w]
        shade = 90 if "front" in draft.path else 160
        frame = np.stack([(x * 255 // w), (y * 255 // h), np.full_like(x, shade)], -1)
        return encode_jpeg(frame.astype("uint8"), width=w, quality=70), {
            "width": draft.width,
            "height": draft.height,
            "fps": float(draft.fps),
            "requested": {"width": draft.width, "height": draft.height, "fps": draft.fps},
        }

    MOTORS = {
        joint: {"homing_offset": 10 * i, "range_min": 800 + i, "range_max": 3200 + i}
        for i, joint in enumerate(JOINTS)
    }

    def read_motors(self, role: str, port: str, serial: str | None) -> calibcheck.Calibration:
        """The pretend motors' calibration (the leader's offsets differ from the follower's)."""
        if port == self.unplugged:
            raise calibcheck.CalibCheckError(f"the {role} arm did not answer on {port} (mock)")
        if role in self.written:  # calibrated (or written) on the page: the motors hold that now
            return {j: dict(v) for j, v in self.written[role].items()}
        shift = 0 if role == "follower" else 1
        return {
            j: {**v, "homing_offset": v["homing_offset"] + shift} for j, v in self.MOTORS.items()
        }

    def calib_bus(self, role: str, port: str, serial: str | None) -> calibsession.CalibBus:
        """Pretend motors for a calibration; what is written there is what a later read sees."""
        bench = self

        class Bus(calibsession.MockCalibBus):
            def write(self, calibration):
                super().write(calibration)
                bench.written[role] = {
                    j: {f: v[f] for f in calibcheck.FIELDS} for j, v in calibration.items()
                }

        return Bus(role)

    def wizard(self, *, persist_mock: bool = False, port_wait_s: float = 0.0) -> Wizard:
        return Wizard(
            scan=self.scan,
            probe=self.probe,
            camera_list=self.camera_list,
            on_step=self.on_step,
            detect=self.detect,
            read_motors=self.read_motors,
            calib_bus=self.calib_bus,
            mock=persist_mock,
            port_wait_s=port_wait_s,
        )


if __name__ == "__main__" and sys.argv[1:2] == ["--probe"]:
    raise SystemExit(_probe_main(sys.argv[2:]))
