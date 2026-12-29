"""HardwareWorker: the single owner of the arms and the camera (docs/architecture.md).

All hardware calls happen on this one thread. The web layer only submits commands and reads the
latest immutable snapshot. ``stop`` / ``estop`` use a fast path that wakes the worker at once.
"""

from __future__ import annotations

import contextlib
import dataclasses
import errno
import logging
import math
import platform
import queue
import re
import shutil
import threading
import time
import uuid
from collections import deque
from collections.abc import Callable
from concurrent.futures import Future, InvalidStateError
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from armlab import __version__, assisted, oscompat, preload, replay, serialports, settings
from armlab.benchmark import TickRing
from armlab.config import ArmConfig, DeviceConfig, SafetyConfig
from armlab.extracameras import ExtraCameras
from armlab.hub import check_request
from armlab.hw import lerobot_compat
from armlab.hw.base import (
    JOINTS,
    OBS_MAX_FRAME_AGE_MS,
    ArmBackend,
    CameraBackend,
    CameraFrameError,
    Positions,
)
from armlab.motion import (
    Move,
    RestPose,
    clip,
    lerp,
    limit_step,
    load_rest,
    move_duration,
    save_rest,
)
from armlab.policy import POLICY_LOOK_S, POLICY_SECONDS, PolicyRun, RunnableModel
from armlab.preview import MAX_FRAME_AGE_MS, PreviewEncoder
from armlab.preview import unavailable as preview_unavailable
from armlab.previewhub import PreviewHub
from armlab.protocol import (
    Ack,
    CalibrationStatus,
    CameraKeyStatus,
    CameraStatus,
    Command,
    CommandType,
    EpisodeStats,
    ErrorCode,
    ErrorMsg,
    FailureHint,
    HealthSampleStatus,
    HostStatus,
    JobStatus,
    ModelStatus,
    ReleasedForUndo,
    ReplayStatus,
    RestoredScene,
    RestStatus,
    State,
    StatusSnapshot,
)
from armlab.recording import (
    NAME_RE,
    DatasetBackend,
    DatasetConflict,
    DatasetFactory,
    append_problem,
    disk_shortfall,
    episode_bytes,
    episodes_in,
    free_bytes,
    list_datasets,
    new_sidecar,
    read_sidecar,
    remove_new_dataset,
    trash_dataset,
    validate_request,
    verify_dataset,
    write_sidecar,
)
from armlab.replay import Planned, Recorded, ReplayRun, ReplayUnsupported
from armlab.safety import HealthFilter, SafetyEvent, evaluate
from armlab.sim import scenefile
from armlab.sim import settings as sim_settings
from armlab.sim.scene import DEFAULT_SCENE, GRIPPER_TURNS, MAX_SEED
from armlab.state import check_transition, is_allowed, is_valid_transition
from armlab.streaming_video import StreamingEncodeError
from armlab.sysload import CpuSampler, TempSampler, rss_mb
from armlab.takepreview import TakePreview
from armlab.targets import target as find_target
from armlab.transfer_files import SOURCES

log = logging.getLogger(__name__)

PREVIEW_MODES = ("off", "low", "normal")
PREVIEW_MAX_FPS = 60.0
PREVIEW_WIDTHS = (320, 640)
PORT_CHECK_S = 1.0  # how often the USB adapters' device paths are checked
PORT_LIST_S = 3.0  # how often the OS port list is refreshed (Windows enumeration can be slow)
PERCENTILES_EVERY_S = 1.0  # how often the tick p99 values are recomputed for the status
DISK_CHECK_S = 5.0  # how often the free disk space is read for the status
DISK_MAX_THREADS = 4  # cap stuck probes on dead network mounts
TIMING_SLACK = 0.03  # share of frames an episode may miss before it is marked
DUP_FRAMES_OK = 0.05  # share of reused camera frames before it is marked
REALTIME_OK = 0.95  # simulated time per elapsed time below which an episode is marked
CAMERA_LATE = "No new camera picture, so the next episode did not start. Press Next to try again."
SCENE_WAIT_S = 1.0  # longest wait for the simulated cube's new place and pictures of it
NOT_IN_BIN = "The {} was not in the {}, so this episode was not kept."
SCENE_BLOCKED = "The {} could not be placed. Move the arm away, then press Next."
REC_STATES = frozenset({State.RECORDING, State.RESETTING, State.SAVING})
MONITORED = (
    frozenset({State.IDLE, State.TELEOP, State.PARKING, State.POLICY, State.REPLAY})
    | {State.ESTOP, State.ERROR}
    | REC_STATES
)
# Control runs at teleop_hz in all of these, recording included (frames are taken every 2nd tick).
FAST_STATES = frozenset(
    {
        State.TELEOP,
        State.PARKING,
        State.POLICY,
        State.REPLAY,
        State.RECORDING,
        State.RESETTING,
        State.SAVING,
    }
)
MOTION_STATES = FAST_STATES  # states that keep a Move / phase
SIM_ONLY = "Episodes are replayed on the simulated arm only."
BY_HAND_ONLY = "Only a simulated arm is moved joint by joint."
BY_HAND_SPEED = 90.0  # degrees (or percent of the gripper) per second
BY_HAND_REST_S = 0.7  # it waits this long for the next place before it is still
HOLD_FAILED = (
    "STOP: the arm could not be held, so the panel is locked like E-STOP (torque is still on)"
)
CAMERA_WAIT_LOG_MS = 150
CAMERA_SILENT_S = 3.0  # no new frame for this long outside a recording -> camera warning
CAMERA_VERIFY_S = 2.0  # a reopened camera must deliver a second, newer frame within this
CAMERA_RETRY_S = (2.0, 5.0, 10.0, 30.0)  # waits between automatic reconnects; the last repeats
EXTRA_CLOSE_TIMEOUT_S = 5.0  # longest wait for the cameras after the first one to close
CAMERA_JOIN_TIMEOUT_S = 15.0  # longest wait for a running reconnect before the hardware closes
CAMERA_SILENT_MSG = "Camera sends no frames: reconnecting. If it keeps failing, check its cable."


def _extra_camera_msg(keys: list[str]) -> str:
    """While recording: these cameras are then reopened only when the user asks for it."""
    names = ", ".join(repr(k) for k in keys)
    many = len(keys) > 1
    return (
        f"Camera{'s' if many else ''} {names} send{'' if many else 's'} no frames: check the "
        f"cable, then reopen {'them' if many else 'it'}, or disconnect and connect again. "
        "No episode is recorded until then."
    )


CAMERA_RECONNECTING_MSG = "Reconnecting the camera..."
COMM_ERRNOS = {errno.EIO, errno.ENXIO, errno.ENODEV, errno.EBADF, errno.EPIPE}
# Windows error codes of a serial port whose USB device went away: file not found, bad command,
# device not functioning, no such device, operation aborted, device not connected.
COMM_WINERRORS = {2, 22, 31, 433, 995, 1167}
# One failed bus read (a glitch, a loose cable for a moment) must not let go of the arm: the bus
# counts as lost after COMM_CONFIRM_N errors within COMM_CONFIRM_S (the loop runs every 16-100 ms,
# so a dead bus is confirmed within a few ticks), or at once when the adapter is gone from the
# system. Until then the follower is held and the loop carries on. Validate on real hardware.
SIM_PREVIEW_QUALITY = 90  # hard edges and flat colours show what JPEG leaves out
COMM_CONFIRM_N = 3
COMM_CONFIRM_S = 0.5
CLIENT_GONE_GRACE_S = 10.0  # a page reload or short tunnel drop must not end a recording
TAKE_KEPT = "Episode {} was complete, so it was saved."
LOOP_HELD_UP = "The control loop was held up for {:.1f} s, so the arm was stopped."
BG_SHUTDOWN_TIMEOUT_S = 300.0  # longest a background save/finalize may take at shutdown
EXIT_PARK_TIMEOUT_S = 6.0
SETTLE_TOLERANCE = 1.5  # degrees: "arrived" at the rest pose
SETTLE_MAX_S = 1.5  # extra time after the ramp to let the follower catch up
STALL_LOG_MS = 150  # log worker tick gaps longer than this (beyond the expected period)
# A command outside the motion states (connect with camera warm-up and retries, calibration
# reads) legitimately keeps the loop away from its ticks; it counts as hung only after this.
COMMAND_STALE_S = 30.0
# Commands that put the arm in motion never get that allowance: one that is blocked past the
# control timeout (a hung bus read) must not start moving the arm when the call finally returns.
MOTION_COMMANDS = frozenset(
    {
        CommandType.TELEOP_START,
        CommandType.REST_GO,
        CommandType.PARK,
        CommandType.RECORD_START,
        CommandType.REPLAY_HOME,
        CommandType.REPLAY_START,
        CommandType.POLICY_HOME,
        CommandType.POLICY_START,
        CommandType.SIM_JOINTS,
        CommandType.SIM_PLAY,
        CommandType.DISCONNECT,  # with park=true it is a move
    }
)
# "The arm is where the recordings began": degrees, and 0..100 for the gripper.
AT_START = {"gripper": 10.0}
AT_START_DEG = 5.0
# What counts as moved since a movement was planned: degrees, metres, degrees.
PLAN_JOINTS, PLAN_OBJECTS_M, PLAN_OBJECTS_DEG = 3.0, 0.005, 5.0
STOP_KINDS = ("stop", "assistant_stop")  # of the fast path; the others are emergency stops
NEAR_START = 20.0  # how far off a finished move to an episode's start may end
STUCK = "The arm could not reach the start: something is in its way. Move it with teleop first."
TRIAL = re.compile(r"[0-9a-f]{12}/[0-9]{1,4}")  # a try of an evaluation round
START_PROBLEMS = {
    "calibration": "the follower was calibrated again after the model's data was recorded",
    "camera": "a camera sends no fresh pictures",
    "not_at_start": "the arm is not at the start pose; use policy_home first",
}
PUBLISH_MIN_INTERVAL_S = 0.05  # snapshots are rebuilt at most 20 Hz
Result = Ack | ErrorMsg


def _resolve(fut: Future, result) -> None:
    """Set a result unless the caller already gave up (web timeout cancels the future)."""
    with contextlib.suppress(InvalidStateError):
        fut.set_result(result)


def _missing_msg(roles: list[str]) -> str:
    one = len(roles) == 1
    return (
        f"The {' and the '.join(roles)} arm {'was' if one else 'were'} not found. "
        f"Plug in {'its USB cable' if one else 'their USB cables'}, then press Connect again."
    )


def _is_comm_error(exc: BaseException) -> bool:
    """A lost bus (cable pulled, power cut), as opposed to e.g. a full disk or a bad path."""
    if isinstance(exc, ConnectionError) or type(exc).__name__ == "SerialException":
        return True
    if not isinstance(exc, OSError):
        return False
    return exc.errno in COMM_ERRNOS or getattr(exc, "winerror", None) in COMM_WINERRORS


@dataclass(frozen=True)
class _ApplySettings:
    """Internal request to apply LIVE settings on the control thread."""

    device: DeviceConfig
    keys: frozenset[str] | None = None


@dataclass
class RecSession:
    """One recording run (record_start .. finalize)."""

    ds: DatasetBackend
    id: str
    name: str
    task: str
    total: int
    episode_s: float
    countdown_s: float
    fps: float
    every: int  # record a frame every `every`-th control tick (teleop_hz / record_hz)
    sidecar: dict
    index: int = 0  # current episode index
    base: int = 0  # episodes the dataset already had when this session started
    saved: int = 0  # episodes saved by this session
    frames: int = 0  # frames in the current episode buffer
    ticks: int = 0  # control ticks in the current episode
    next_queued: bool = False  # user pressed "next" while the previous episode was saving
    phase_t0: float = 0.0
    stop_requested: bool = False
    follow: bool = True  # keep tele-operating while a background job runs
    bg: threading.Thread | None = None
    bg_kind: str | None = None  # "save" | "finalize"
    bg_error: BaseException | None = None
    bg_t0: float = 0.0
    finalizing: bool = False
    save_failed: bool = False
    recovered: bool = False  # repaired after a failed save or close
    problems: list[str] = field(default_factory=list)  # found by checking the closed dataset
    sidecar_error: OSError | None = None
    camera_note: str | None = None  # an episode was discarded because the camera stopped
    dup_start: int = 0  # camera frame reuse counter when the episode began
    late_ticks: int = 0
    late_max_ms: float = 0.0
    wait_max_ms: float = 0.0
    last: EpisodeStats | None = None  # the newest saved episode
    pending: EpisodeStats | None = None  # the episode being saved
    action_min: Positions = field(default_factory=dict)
    action_max: Positions = field(default_factory=dict)
    source: str = "real"  # see recording.SOURCES
    # simulated arm only
    scene_new: bool = False  # the cube was given a place that no episode has used yet
    scene_wait_t0: float | None = None  # an episode is due and waits for that place
    seed: int | None = None  # of the place the current episode uses
    attempt: int = 0  # takes of the current episode that were discarded
    clock_start: tuple[float, float] | None = None
    only_successes: bool = False  # keep an episode only if the cube ended in the bin
    failed_takes: int = 0  # takes that were not kept for that reason
    review: bool = False  # a finished take waits for the person's decision before it is saved
    kept_by_stop: bool = False  # nobody decided about the take: a stop saved it
    held: bool = False  # ``pending`` is such a take: complete, in the buffer, not saved yet
    redone: int = 0  # takes that the person discarded


def _guard_from(busy: Callable[[str], bool]):
    """A dataset guard for callers that only have a busy check (tests, no job manager)."""

    @contextlib.contextmanager
    def guard(name: str, *, thorough: bool = False):
        yield not busy(name)

    return guard


class Worker:
    def __init__(
        self,
        device: DeviceConfig,
        safety: SafetyConfig,
        follower: ArmBackend,
        leader: ArmBackend,
        camera: CameraBackend | None = None,
        versions: dict[str, str | None] | None = None,
        rest_path: Path | None = None,
        sim_settings_path: Path | None = None,
        dataset_factory: DatasetFactory | None = None,
        dataset_busy: Callable[[str], bool] = lambda name: False,
        dataset_guard: Callable[..., contextlib.AbstractContextManager[bool]] | None = None,
    ) -> None:
        self.device = device
        self.safety = safety
        self.follower = follower
        self.leader = leader
        self.camera = camera
        self._overview = getattr(follower, "overview", None) if device.is_sim else None
        self._overview_ok = False
        self._preview_view = "table" if device.is_sim else "recorded"
        self._preview_angle = "behind"

        self._state = State.DISCONNECTED
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._quit = threading.Event()
        self._last_tick_cpu = 0.0
        self._queue: queue.Queue[tuple[Command, Future[Result]]] = queue.Queue()
        self._fast: list[tuple[str, str, Future[Result], float]] = []
        self._thread: threading.Thread | None = None

        self._hw_connected = False
        self._leader_missing = False  # the simulated arm was connected without its leader
        self._scene_previous: str | None = None
        self._scene_undo: str | None = None
        self._release_failed = False
        self._camera_ok = False
        self._camera_problem: str | None = None  # why the camera is not open
        self._camera_job: threading.Thread | None = None  # reopens the camera off this thread
        self._camera_job_error: str | None = None
        self._camera_leaked: threading.Thread | None = (
            None  # a reconnect or close that would not finish
        )
        self._camera_failures = 0  # reconnects in a row that did not work
        self._camera_retry_at = 0.0
        self._extras = ExtraCameras(follower, retry_s=CAMERA_RETRY_S, verify_s=CAMERA_VERIFY_S)
        self._failure_hint: FailureHint | None = None
        self._error_msg: str | None = None
        self._hold_failed = False  # the last hold did not reach the arm
        self._opening: str | None = None  # dataset a record_start is opening right now
        self._warning: str | None = None
        self._scene_warning: str | None = None  # the last one about a scene that cannot be used
        # about a recording, kept until the next episode: health checks rebuild the warnings
        self._record_note: str | None = None
        self._joints: dict[str, dict[str, float]] = {}
        self._temp: dict[str, dict[str, float]] = {}
        self._health_at: dict[str, float] = {}
        self._snap_health_at: dict[str, float] = {}
        self._health_arm_idx = 0
        self._health_warnings: dict[str, list[str]] = {}
        self._voltage: dict[str, float | None] = {}
        self._calib: dict[str, CalibrationStatus] = {}
        self._preview = "normal"  # user's choice; applied whenever a camera is connected
        self._effective_preview = "normal"
        pv = device.preview
        self._cpu = CpuSampler()
        self._host_temp = TempSampler()
        self._ports: dict[str, bool] = {}
        self._ports_at = -PORT_CHECK_S
        self._port_list: list[serialports.SerialPort] | None = None  # cached OS port list
        self._port_list_at = -PORT_LIST_S
        self._port_list_job: threading.Thread | None = None
        self._comm_errors: deque[float] = deque(maxlen=COMM_CONFIRM_N)
        pv_width = max(pv.width, 640) if device.is_sim else pv.width
        quality = max(pv.quality, SIM_PREVIEW_QUALITY) if device.is_sim else pv.quality
        self._preview_enc = PreviewEncoder(width=pv_width, quality=quality, fps=pv.fps)
        self._extra_previews = PreviewHub(width=pv_width, quality=quality, fps=pv.fps)
        self._clients = 0
        self._metrics: dict[str, float | None] = {}
        self._tick_stamps: deque[float] = deque(maxlen=120)
        self._tick_ms: deque[float] = deque(maxlen=600)
        self._bench_ring = TickRing()
        self._percentiles: dict[str, float] = {}  # refreshed once a second, see _tick_percentiles
        self._percentiles_at = 0.0
        self._next_t = 0.0
        self._late_ms = 0.0  # how much later than planned the current tick started
        self._disk_gb: float | None = None
        self._disk_at = -DISK_CHECK_S
        self._disk_gen = 0
        self._disk_folder: Path | None = None
        self._disk_threads: list[threading.Thread] = []
        self._next_health = 0.0
        self._last_publish = 0.0
        self._last_tick = time.perf_counter()
        self._command_since: float | None = None  # set while _drain handles a command
        self._seq = 0
        self._versions: dict[str, str | None] = {"agent": __version__, "lerobot": None}
        self._versions.update(versions or {})
        self._rest_path = rest_path
        self._rest: RestPose | None = load_rest(rest_path)
        self._sim_settings_path = sim_settings_path
        if device.is_sim and hasattr(follower, "set_gripper_turn"):
            saved = sim_settings.load(sim_settings_path)
            follower.set_gripper_turn(saved["gripper_turn"])
            self._use_saved_scene(saved["scene"])
        self._limits: dict[str, tuple[float, float]] = {}
        self._move: Move | None = None
        self._phase: str | None = None
        self._torque: bool | None = None
        self._limit_hits: set[str] = set()
        self._ticked_once = False
        self._health_filter = HealthFilter(safety)
        self._dataset_factory = dataset_factory
        load = getattr(dataset_factory, "preload", None)
        self._preload = preload.shared(load) if load else None
        self._dataset_busy = dataset_busy  # a background job is working on it
        # Holds a dataset's name for the caller (yields False if somebody else has it): recording
        # start and delete both use it, so they cannot take one dataset at the same time.
        self._dataset_guard = dataset_guard or _guard_from(dataset_busy)
        self._opening_guard: contextlib.ExitStack | None = None
        self._motion_from: float | None = None  # when a slow command's motion really began
        self._rec: RecSession | None = None
        self._client_gone_at: float | None = None
        self._take_preview: TakePreview | None = None  # of the take being recorded or decided on
        self._take_unsubscribe: Callable[[], None] | None = None
        self._model: RunnableModel | None = None  # set by other threads, see set_model
        self._policy: PolicyRun | None = None
        self._policy_note: str | None = None  # why the last run ended early
        self._attempt: dict[str, Any] | None = None  # the last run, as ModelStatus names it
        self._assisted = assisted.Assisted()
        self._stops = 0  # how often Stop or E-STOP was pressed, by anyone
        self._scene_asked: int | None = None  # the seed of the last reset, until the arm moves
        self._episode: Recorded | None = None  # set by other threads, see load_replay
        self._replay: ReplayRun | None = None
        self._replay_end: tuple[str, str | None] | None = None  # how the last one ended, why
        self._replay_homing: str | None = None  # episode whose first pose the arm is moving to
        self._replay_homed: str | None = None  # it finished that move and was not moved since
        self._cube_moved = False  # the cube of the last replay is not where it was recorded
        self._dup_base = 0
        self._snap = StatusSnapshot(versions=self._versions)

    # ------------------------------------------------------------------ public (any thread)

    def start(self) -> None:
        if self._thread is not None:
            return
        self._last_tick = time.perf_counter()
        if self._preload is not None:
            self._preload.start()
        self._thread = threading.Thread(target=self._run, name="armlab-worker", daemon=True)
        self._thread.start()
        self._preview_enc.start()

    def shutdown(self, timeout: float = BG_SHUTDOWN_TIMEOUT_S + 15.0) -> bool:
        self._quit.set()
        self._wake.set()
        if self._thread is not None and self._thread.ident is not None:
            self._thread.join(timeout)
        if self._preload is not None and self._preload.running():
            # A mode change or exit must not run into a half-done import.
            self._preload.wait(timeout)
        with self._lock:
            model, self._model = self._model, None
        if model is not None:
            model.client.close()
        preview_stopped = self._preview_enc.stop()
        preview_stopped = self._extra_previews.stop() and preview_stopped
        return (
            preview_stopped
            and (self._thread is None or not self._thread.is_alive())
            and not self._hw_connected
            and not self._release_failed
            and self._camera_leaked is None
            and self._camera_job is None
            and self._rec is None
        )

    def setup_refusal(self) -> str | None:
        """The runtime has stopped admitting commands before calling this."""
        if self.snapshot().worker_stale:
            return "The control worker is unresponsive."
        if self._state is not State.DISCONNECTED or self._hw_connected:
            return "Disconnect the arms before running setup."
        if self._rec is not None or self._opening is not None:
            return "Finish the recording before running setup."
        if self._release_failed or self._camera_leaked is not None or self._camera_job is not None:
            return "Hardware release could not be confirmed. Restart the agent before setup."
        return None

    def _live_state_refusal(self) -> str | None:
        if self._rec is not None or self._opening is not None or self._state in REC_STATES:
            return "Finish the recording first."
        if self._policy is not None or self._state is State.POLICY:
            return "Stop the model first."
        if self._replay is not None or self._state is State.REPLAY:
            return "Stop the replay first."
        if self._state is State.ESTOP:
            return "Unlock first."
        if self._state not in (State.DISCONNECTED, State.IDLE, State.TELEOP):
            return "Wait for the current move to finish."
        return None

    def live_settings_refusal(self) -> str | None:
        if self.snapshot().worker_stale:
            return "The control worker is unresponsive."
        return self._live_state_refusal()

    def apply_settings(
        self,
        device: DeviceConfig,
        *,
        keys: frozenset[str] | None = None,
        timeout: float = COMMAND_STALE_S,
    ) -> None:
        """Apply LIVE settings on the worker thread without disconnecting or restarting.

        Raises RuntimeError when a recording, model, replay, E-STOP or move is active.
        """
        wanted = settings.LIVE if keys is None else (frozenset(keys) & settings.LIVE)
        if "loop.record_hz" in wanted:
            teleop_hz, record_hz = self.device.loop.teleop_hz, device.loop.record_hz
            if record_hz <= 0 or record_hz > teleop_hz or teleop_hz % record_hz != 0:
                raise ValueError(
                    f"loop.record_hz ({record_hz:g}) must divide loop.teleop_hz ({teleop_hz:g})"
                )
        if self._quit.is_set():
            raise RuntimeError("The control worker is stopping.")
        if self._thread is None or threading.current_thread() is self._thread:
            self._apply_settings_now(device, wanted)
            return
        if self.snapshot().worker_stale:
            raise RuntimeError("The control worker is unresponsive.")
        fut: Future[None] = Future()
        self._queue.put((_ApplySettings(device, wanted), fut))
        self._wake.set()
        try:
            fut.result(timeout=timeout)
        except (TimeoutError, FutureTimeout) as exc:
            if fut.cancel():
                raise RuntimeError("Timed out waiting to apply settings.") from exc
            # Already running on (or finished on) the control thread: return its real result.
            fut.result()

    def _apply_settings_now(self, device: DeviceConfig, keys: frozenset[str] | None = None) -> None:
        """Apply requested LIVE fields in memory on the control thread (zero disk I/O),
        rolling back all in-memory state if any step fails."""
        if reason := self._live_state_refusal():
            raise RuntimeError(reason)
        wanted = settings.LIVE if keys is None else (keys & settings.LIVE)
        if not wanted:
            return
        old_device = self.device
        old_enc = (
            self._preview_enc.normal_fps,
            self._preview_enc.width,
            self._preview_enc.quality,
        )
        old_hub = (
            self._extra_previews._fps,
            self._extra_previews._width,
            self._extra_previews._quality,
        )

        pv_updates = {
            key.split(".", 1)[1]: getattr(device.preview, key.split(".", 1)[1])
            for key in wanted
            if key.startswith("preview.")
        }
        ds_updates = {
            key.split(".", 1)[1]: getattr(device.datasets, key.split(".", 1)[1])
            for key in wanted
            if key.startswith("datasets.")
        }
        loop_updates = {"record_hz": device.loop.record_hz} if "loop.record_hz" in wanted else {}
        updates: dict[str, Any] = {}
        if pv_updates:
            updates["preview"] = old_device.preview.model_copy(update=pv_updates)
        if ds_updates:
            updates["datasets"] = old_device.datasets.model_copy(update=ds_updates)
        if loop_updates:
            updates["loop"] = old_device.loop.model_copy(update=loop_updates)
        updated = old_device.model_copy(update=updates)

        try:
            if pv_updates:
                pv = updated.preview
                pv_width = max(pv.width, 640) if updated.is_sim else pv.width
                quality = max(pv.quality, SIM_PREVIEW_QUALITY) if updated.is_sim else pv.quality
                self._preview_enc.configure(fps=pv.fps, width=pv_width, quality=quality)
                self._extra_previews.configure(fps=pv.fps, width=pv_width, quality=quality)
            self.device = updated
            if pv_updates:
                self._apply_preview()
            if updated.datasets.write_root != old_device.datasets.write_root:
                with self._lock:
                    self._disk_gen += 1
                    self._disk_gb = None
                self._disk_at = -DISK_CHECK_S
                self._disk_folder = None
            self._publish(force=True)
        except Exception:
            self.device = old_device
            with contextlib.suppress(Exception):
                self._preview_enc.configure(fps=old_enc[0], width=old_enc[1], quality=old_enc[2])
            with contextlib.suppress(Exception):
                self._extra_previews.configure(fps=old_hub[0], width=old_hub[1], quality=old_hub[2])
            with contextlib.suppress(Exception):
                self._apply_preview()
            # A number that was given to a probe is never used again: its answer may still come.
            with self._lock:
                self._disk_gen += 1
                self._disk_gb = None
            self._disk_at, self._disk_folder = -DISK_CHECK_S, None
            with contextlib.suppress(Exception):
                self._publish(force=True)
            raise

    def submit(self, cmd: Command) -> Future[Result]:
        fut: Future[Result] = Future()
        if self._quit.is_set():
            fut.set_result(self._shutting_down(cmd.id, cmd.type.value))
            return fut
        if cmd.type not in (CommandType.STOP, CommandType.ESTOP) and self.snapshot().worker_stale:
            fut.set_result(self._err(cmd, ErrorCode.BUSY, "The control worker is unresponsive."))
            return fut
        if cmd.type is CommandType.ASSISTANT_ALLOW:  # good for the panel that is open now
            args = {**cmd.args, "panel": self._assisted.panel}
            cmd = cmd.model_copy(update={"args": args})
        self._queue.put((cmd, fut))
        self._wake.set()
        return fut

    def request_stop(self, cmd_id: str, *, person: bool = True) -> Future[Result]:
        """``person``: False when an AI app asked for it, which may then go on at once."""
        return self._fast_request("stop" if person else "assistant_stop", cmd_id)

    def assistant_gone(self, call: str) -> None:
        """Nobody waits for this call of an AI app any more: what it moves stops. Any thread."""
        self._assisted.give_up(call)
        self._wake.set()

    def request_estop(self, cmd_id: str) -> Future[Result]:
        return self._fast_request("estop", cmd_id)

    def request_handoff_estop(self, cmd_id: str) -> Future[Result]:
        """Carry an emergency received during a mode change into the new disconnected worker."""
        return self._fast_request("handoff_estop", cmd_id)

    def snapshot(self) -> StatusSnapshot:
        with self._lock:
            snap = self._snap
            health_at = self._snap_health_at
        now = time.perf_counter()
        silent_for = now - self._last_tick
        limit_s = self.safety.worker_tick_timeout_ms / 1000
        command_since = self._command_since
        if command_since is not None and snap.state not in MOTION_STATES:
            # Busy with a slow command while nothing moves: not unresponsive. Later commands
            # queue behind it instead of being refused.
            silent_for, limit_s = now - command_since, max(limit_s, COMMAND_STALE_S)
        if self._loading():
            limit_s = max(limit_s, COMMAND_STALE_S)
        worker_stale = self._thread is not None and (
            not self._thread.is_alive() or silent_for > limit_s
        )
        updates = {}
        if health_at:
            updates["health_samples"] = {
                role: sample.model_copy(
                    update={
                        "age_ms": round((now - health_at[role]) * 1000, 1),
                        "live": sample.live and not worker_stale,
                    }
                )
                for role, sample in snap.health_samples.items()
            }
        if worker_stale:
            updates.update(
                worker_stale=True,
                hz=None,
                torque=None,
                failure_hint=FailureHint.LINK_LOST,
                message=f"Worker not responding for {silent_for:.1f} s",
            )
        return snap.model_copy(update=updates) if updates else snap

    def set_clients(self, n: int) -> None:
        self._clients = n
        if n == 0:
            self._assisted.panel_gone()  # whoever has control next did not allow it

    def client_gone(self) -> None:
        # TELEOP keeps running (a person is at the arm). A recording discards the episode in
        # progress and stops; the worker acts on the flag in its own thread.
        log.info("last web client gone (state=%s)", self._state.value)
        self._client_gone_at = time.perf_counter()

    def policy_running(self) -> bool:
        return self._state is State.POLICY

    def set_model(self, model: RunnableModel | None) -> None:
        """Take over a model (its process may still be loading) and end the one before."""
        with self._lock:
            if self._policy is not None:
                raise RuntimeError("Stop the running model first.")
            if self._quit.is_set():
                raise RuntimeError("The agent is shutting down.")
            old, self._model = self._model, model
        self._policy_note = self._attempt = None
        if old is not None:
            old.client.close()

    def load_replay(self, name: str, dataset_id: str, episode: int) -> None:
        """Read an episode for ``replay_start``. Any thread but the control thread. ValueError: it
        cannot be played; RuntimeError: not now, or not with this arm."""
        if not self._can_replay():
            raise ReplayUnsupported(SIM_ONLY)
        if type(episode) is not int or episode < 0:
            raise ValueError("episode must be a number from 0")
        self._replay_idle()
        if self.recording_dataset() is not None:
            raise RuntimeError("Finish the recording first.")
        found = [d for d in self.datasets() if (d["name"], d["dataset_id"]) == (name, dataset_id)]
        if not found:
            raise DatasetConflict("dataset changed or disappeared; select it again")
        row = found[0]
        if row["linked"] or row["recording_status"] in ("in_progress", "incomplete", "invalid"):
            raise ValueError("This dataset cannot be played: it is not complete.")
        with self._dataset_guard(name, thorough=True) as free:
            if not free:
                raise RuntimeError("a job or command is working on this dataset")
            verify_dataset(Path(row["path"]), dataset_id)
            loaded = replay.load(Path(row["path"]), episode)
        self._set_episode(dataclasses.replace(loaded, dataset=name, dataset_id=dataset_id))

    def unload_replay(self) -> None:
        self._set_episode(None)

    def _replay_idle(self) -> None:
        if self._replay is not None:
            raise RuntimeError("Stop the replay first.")

    def _set_episode(self, episode: Recorded | None) -> None:
        with self._lock:
            self._replay_idle()
            self._episode, self._replay_end, self._cube_moved = episode, None, False

    def camera_jpeg(self) -> bytes | None:
        """JPEG of the newest frame, or None. Safe from any thread: ``read_latest`` only peeks
        at the camera's lock-protected buffer (the documented exception to worker-only access)."""
        camera = self._selected_preview_camera()
        if camera is None:
            return None
        try:
            frame, _ = camera.read_latest(max_age_ms=1000)
            from armlab.preview import encode_jpeg

            return encode_jpeg(frame, quality=self.device.preview.quality)
        except Exception as exc:  # noqa: BLE001 - camera closing, stale frame, encoder error
            log.debug("snapshot unavailable: %s", exc)
            return None

    def preview_latest(self) -> tuple[int, bytes] | None:
        """(sequence number, JPEG) of the newest preview frame, or None. Any thread."""
        if not self.preview_active():
            return None
        return self._preview_enc.latest()

    def preview_subscribe(self, callback: Callable[[], None]) -> Callable[[], None]:
        """Run ``callback`` after every new preview JPEG (preview thread); returns unsubscribe."""
        return self._preview_enc.subscribe(callback)

    def extra_preview_latest(self, camera: str) -> tuple[int, bytes] | None:
        """``preview_latest`` for a camera other than the primary one."""
        return self._extra_previews.latest(camera)

    def extra_preview_subscribe(
        self, camera: str, *, width: int, fps: int, callback: Callable[[], None]
    ) -> Callable[[], None]:
        """``preview_subscribe`` for a camera other than the primary one, in the size and rate the
        viewer needs. It stays through a reconnect; without the arm there are no pictures."""
        return self._extra_previews.subscribe(camera, width=width, fps=fps, callback=callback)

    def live_pose(self) -> dict[str, dict] | None:
        """The simulated arm and the objects around it, newer than the status; None for a real one.
        Any thread."""
        read = getattr(self.follower, "live_pose", None)
        return None if read is None else read()

    def scene_now(self) -> dict[str, Any] | None:
        """How everything on the simulated table is now, and what a movement there has to keep to;
        None: there is no such table. Any thread."""
        if not self.device.is_sim or not hasattr(self.follower, "scene_info"):
            return None
        while True:  # both of the same moment: a reset can come between them
            resets, live = self.follower.scene_resets, self.follower.live_pose()
            if live is None:
                return None
            if self.follower.scene_resets == resets:
                break
        info = self.follower.scene_info()
        return {
            "scene": info["scene"],
            "scene_id": info["scene_id"],
            "file": self.follower.scene_file,  # None: a built-in one
            "gripper_turn": info["gripper_turn"],
            "resets": resets,
            "resets_then": self._assisted.resets,  # as the last movement of an AI app ended
            "joints": live["follower"],
            "objects": live["objects"],
            "limits": {
                "max_speed": self.safety.policy_max_speed,
                "max_relative_target": self.device.robot.max_relative_target,
                "joint_margin_deg": self.safety.joint_margin_deg,
            },
        }

    def take_preview(self, token: str | None) -> tuple[list[float], list[bytes]] | None:
        """Times and JPEGs of the take that waits in "review"; None if ``token`` is not of its
        visit to that phase. Any thread."""
        kept = self._take_preview  # first: a decision made meanwhile then shows in the status
        with self._lock:
            job = self._snap.job
        if job.phase != "review" or token != job.phase_token or kept is None:
            return None
        return kept.read()

    def _collect_take(self) -> None:
        """Keep the preview pictures of the episode that begins now."""
        kept, began, encoder = TakePreview(), time.perf_counter(), self._preview_enc

        def add() -> None:  # on the preview thread; a late call can only reach its own take
            latest = encoder.latest()
            if latest is not None:
                kept.add(latest[1], time.perf_counter() - began)

        self._take_preview = kept
        self._take_unsubscribe = encoder.subscribe(add)

    def _end_collecting(self) -> None:
        unsubscribe, self._take_unsubscribe = self._take_unsubscribe, None
        if unsubscribe is not None:
            unsubscribe()

    def _selected_preview_camera(self) -> CameraBackend | None:
        if self._preview_view == "table":
            return self._overview if self._overview_ok else None
        return self.camera if self._camera_ok else None

    def preview_active(self) -> bool:
        return self._selected_preview_camera() is not None and self._effective_preview != "off"

    def datasets(self) -> list[dict]:
        follower_calib = self._calib.get("follower")
        sha = follower_calib.sha256 if follower_calib else None
        d = self.device.datasets
        rec = self._rec
        return list_datasets(
            d.write_root, d.read_roots, sha, active_path=None if rec is None else rec.ds.path
        )

    def _check_writable_dataset(
        self, name: str, expected: str | None, *, datasets: Any | None = None
    ) -> None:
        if not NAME_RE.fullmatch(name):
            raise ValueError("not a writable dataset name")
        config = datasets if datasets is not None else self.device.datasets
        path = Path(config.write_root).expanduser() / name
        if path.resolve() != path.parent.resolve() / name:
            raise DatasetConflict("cannot edit a linked dataset")
        if expected is not None:
            verify_dataset(path, expected)
        elif any(
            (Path(root) / name / "meta/info.json").is_file()
            and (Path(root) / name).resolve() != path.resolve()
            for root in config.read_roots
        ):
            raise DatasetConflict("select the writable dataset explicitly")

    def dataset_path(self, dataset_id: str) -> Path:
        """The folder of a listed dataset, to read it. FileNotFoundError when there is none;
        DatasetConflict while it is being recorded (its files are half written). Any thread."""
        for row in self.datasets():
            if row["dataset_id"] != dataset_id or row["linked"]:
                continue
            active = (self.recording_dataset() or "").casefold()
            if active and row["root_kind"] == "write" and row["name"].casefold() == active:
                raise DatasetConflict("This dataset is being recorded. Open it afterwards.")
            return Path(row["path"])
        raise FileNotFoundError(dataset_id)

    def recording_dataset(self) -> str | None:
        """The dataset being recorded, or just being opened for recording. Any thread."""
        return self._opening or self.snapshot().job.dataset

    def delete_dataset(self, name: str, dataset_id: str | None = None) -> Path:
        """Move a dataset to the trash. Any thread; RuntimeError while it is being recorded."""
        if not NAME_RE.fullmatch(name):  # before the busy check, which creates a lock file
            raise ValueError("not a writable dataset name")
        if (self.recording_dataset() or "").casefold() == name.casefold():
            raise RuntimeError("this dataset is being recorded")
        with self._dataset_guard(name, thorough=True) as free:  # not the control thread
            if not free:
                raise RuntimeError("a job or command is working on this dataset")
            # Looked at again with the name held: a recording that began since is seen now.
            if (self.recording_dataset() or "").casefold() == name.casefold():
                raise RuntimeError("this dataset is being recorded")
            datasets = self.device.datasets
            self._check_writable_dataset(name, dataset_id, datasets=datasets)
            return trash_dataset(datasets.write_root, name)

    def job_params(self, kind: str, dataset: str | None, params: dict) -> dict:
        """Check a job request and fill in the dataset's folder. Any thread; raises ValueError."""
        if kind in ("merge_datasets", "merge_check"):  # the check is not a job, and needs no name
            return self._merge_params(dataset, params, named=kind == "merge_datasets")
        if not dataset or not isinstance(dataset, str):
            raise ValueError("a dataset name is needed")
        if "path" in params:
            raise ValueError("select a dataset from the list instead of supplying a path")
        options = {
            "delete_episodes": {"episodes"},
            "hub_push": {"repo_id", "private", "license", "approval"},
            "ssh_send": {"target", "approval"},
            "train": set(),  # not a local job: only the dataset is looked up here
        }.get(kind)
        if options is None:
            raise ValueError("unknown job kind")
        if params.keys() - options - {"dataset_id"}:
            raise ValueError("unexpected job option")
        found = [d for d in self.datasets() if d["name"] == dataset]
        if "dataset_id" in params:
            found = [d for d in found if d["dataset_id"] == params["dataset_id"]]
            if not found:
                raise DatasetConflict("dataset changed or disappeared; select it again")
        if not found:
            raise ValueError("no such dataset")
        if len(found) != 1:
            raise DatasetConflict("multiple datasets have this name; select a folder")
        row = found[0]
        if row["linked"]:
            raise ValueError("select the original dataset in a configured root")
        if kind == "delete_episodes" and (
            row["root_kind"] != "write" or not NAME_RE.fullmatch(dataset)
        ):
            raise ValueError("no such dataset in the writable folder")
        source = {"path": row["path"], "dataset_id": row["dataset_id"]}
        if "approval" in params:
            approval = params["approval"]
            if not isinstance(approval, str) or not re.fullmatch(r"[0-9a-f]{64}", approval):
                raise ValueError("review the transfer before approving it")
            source["approval"] = approval
        if kind == "train":
            return source
        if kind == "delete_episodes":
            episodes = params.get("episodes")
            if not isinstance(episodes, list) or not episodes:
                raise ValueError("episodes: a list of episode numbers")
            if not all(type(e) is int and e >= 0 for e in episodes):
                raise ValueError("episodes: a list of episode numbers")
            return {**source, "episodes": episodes}
        if kind == "hub_push":
            repo_id, private, license_ = check_request(
                params.get("repo_id"),
                params.get("private", True),
                params.get("license", "apache-2.0"),
            )
            if "license" in params:
                source["license"] = license_
            return {**source, "repo_id": repo_id, "private": private}
        name = params.get("target")
        if not isinstance(name, str) or not name:
            raise ValueError("select a configured SSH target")
        find_target(name)
        return {**source, "target": name}

    def _merge_params(self, name: str | None, params: dict, *, named: bool) -> dict:
        from armlab import dataset_import

        wanted = params.get("datasets")
        if params.keys() != {"datasets"} or not isinstance(wanted, list):
            raise ValueError("select the datasets from the list")
        for item in wanted:
            if (
                not isinstance(item, dict)
                or not {"name", "dataset_id"} <= item.keys() <= {"name", "dataset_id", "source"}
                or not all(isinstance(value, str) for value in item.values())
            ):
                raise ValueError("each dataset needs its name and dataset_id")
            if item.get("source", "real") not in SOURCES:
                raise ValueError("a source is real, sim or mock")
        if len(wanted) < 2:
            raise ValueError("select at least two datasets")
        listed = {(d["name"], d["dataset_id"]): d for d in self.datasets()}
        rows = [listed.get((item["name"], item["dataset_id"])) for item in wanted]
        if None in rows:
            raise DatasetConflict("dataset changed or disappeared; select it again")
        if any(row["linked"] for row in rows):
            raise ValueError("select the original dataset in a configured root")
        if len({row["path"] for row in rows}) != len(rows):
            raise ValueError("select each dataset once")
        root = Path(self.device.datasets.write_root).expanduser().resolve()
        if named:
            try:
                dataset_import.check_target(root, name)
            except ValueError as exc:
                if str(exc) == dataset_import.TAKEN:
                    raise DatasetConflict(str(exc)) from None
                raise
        return {
            "paths": [row["path"] for row in rows],
            "dataset_ids": [row["dataset_id"] for row in rows],
            "names": [row["name"] for row in rows],
            "given": [item.get("source") for item in wanted],
            "write_root": str(root),
            **({"name": name} if named else {}),
        }

    def public_config(self) -> dict:
        d = self.device
        return {
            "name": d.name,
            "host": platform.node(),  # the computer the agent runs on, for the panel header
            "mock": d.is_mock,
            "sim": d.is_sim,
            "recording_unavailable": self._recording_unavailable(),
            "preview_unavailable": preview_unavailable(),
            "robot": {"id": d.robot.id, "port": d.robot.port},
            "teleop": {"id": d.teleop.id, "port": d.teleop.port},
            "cameras": {
                k: {"path": c.path, "fps": c.fps, "width": c.width, "height": c.height}
                for k, c in d.cameras.items()
            },
            "loop": d.loop.model_dump(),
            "estop_mode": self.safety.estop_mode,
            "temperature_c": self.safety.temperature_c.model_dump(),
            "voltage_v": self.safety.voltage_v.model_dump(),
        }

    # ------------------------------------------------------------------ fast path

    def _fast_request(self, kind: str, cmd_id: str) -> Future[Result]:
        fut: Future[Result] = Future()
        with self._lock:
            self._fast.append((kind, cmd_id, fut, time.perf_counter()))
        self._wake.set()
        return fut

    def _process_fast(self) -> bool:
        """Handle waiting stop / estop requests; True if there were any."""
        with self._lock:
            pending, self._fast = self._fast, []
        self._stops += len(pending)
        # estop first, then stop. Publish the safety state before its acknowledgement.
        replies = []
        for kind, cmd_id, fut, t0 in sorted(pending, key=lambda p: p[0] in STOP_KINDS):
            if kind == "assistant_stop":
                kind = "stop"
            else:
                self._assisted.person_stopped(time.perf_counter(), emergency=kind != "stop")
            try:
                if kind in ("estop", "handoff_estop"):
                    if kind == "handoff_estop" and self._state is State.DISCONNECTED:
                        self._set_state(State.ESTOP)
                    kind = "estop"
                    problem = self._do_estop(t0)
                    reply = (
                        ErrorMsg(id=cmd_id, cmd=kind, code=ErrorCode.INTERNAL, message=problem)
                        if problem
                        else Ack(id=cmd_id, cmd=kind)
                    )
                else:
                    self._do_stop()
                    reply = Ack(id=cmd_id, cmd=kind)
            except Exception as exc:  # noqa: BLE001
                log.exception("fast path %s failed", kind)
                reply = ErrorMsg(id=cmd_id, cmd=kind, code=ErrorCode.INTERNAL, message=str(exc))
            replies.append((fut, reply))
        if pending:
            try:
                self._publish(force=True)
            finally:
                for fut, reply in replies:
                    _resolve(fut, reply)
        return bool(pending)

    # ------------------------------------------------------------------ main loop

    def _run(self) -> None:
        log.info("worker started (device=%s)", self.device.name)
        try:
            while not self._quit.is_set():
                self._wake.clear()
                try:
                    self._process_fast()
                    self._trip_control_timeout(time.perf_counter())
                    self._drain()
                    now = time.perf_counter()
                    if self._trip_control_timeout(now):  # a slow command can be the gap
                        continue
                    if now >= self._next_t:
                        self._tick(now)
                except Exception as exc:  # noqa: BLE001
                    self._fail_guarded(exc)
                wait = max(0.0, self._next_t - time.perf_counter())
                self._wake.wait(wait)
        finally:
            self._cleanup_on_exit()
            self._answer_pending()
            log.info("worker stopped")

    def _answer_pending(self) -> None:
        """At shutdown nobody is left to handle waiting requests: answer them instead of letting
        their callers time out."""
        with self._lock:
            pending, self._fast = self._fast, []
        for kind, cmd_id, fut, _ in pending:
            _resolve(fut, self._shutting_down(cmd_id, kind))
        while True:
            try:
                cmd, fut = self._queue.get_nowait()
            except queue.Empty:
                return
            if isinstance(cmd, _ApplySettings):
                if not fut.done():
                    fut.set_exception(RuntimeError("agent shutting down"))
                continue
            _resolve(fut, self._shutting_down(cmd.id, cmd.type.value))

    @staticmethod
    def _shutting_down(cmd_id: str, kind: str) -> ErrorMsg:
        return ErrorMsg(
            id=cmd_id, cmd=kind, code=ErrorCode.CANCELLED, message="agent shutting down"
        )

    def _fail_guarded(self, exc: Exception) -> None:
        """_fail never raises by design; this keeps the worker thread alive even if it did."""
        try:
            self._fail(exc)
            self._publish(force=True)  # the failed tick never reached its own publish
        except Exception:  # noqa: BLE001
            log.exception("handling the worker error failed")

    def _period(self) -> float:
        if self._state in FAST_STATES:
            hz = self.device.loop.teleop_hz
        else:
            hz = self.device.loop.idle_hz
        return 1.0 / hz

    def _expired_motion_start(self, cmd: Command, started: float) -> bool:
        """A motion command that took longer than the control timeout is answered with an error
        and the arm is stopped, even when the call itself finally succeeded."""
        late = (time.perf_counter() - started) * 1000 > self.safety.worker_tick_timeout_ms
        if not (late and cmd.type in MOTION_COMMANDS and self._state in MOTION_STATES):
            return False
        log.warning("%s took too long; latching emergency stop", cmd.type.value)
        self._do_estop(time.perf_counter())
        return True

    def _trip_control_timeout(self, now: float) -> bool:
        if (
            self._thread is not None
            and self._state in MOTION_STATES
            and (now - self._last_tick) * 1000 > self.safety.worker_tick_timeout_ms
        ):
            gap_s = now - self._last_tick
            # Little processor time: the loop waited (a device, a lock) or the whole computer
            # stood still. Much: our own code was busy.
            log.warning(
                "control tick timed out: no tick for %.0f ms, %.0f ms of it processor time of this"
                " thread; latching emergency stop",
                gap_s * 1000,
                (time.thread_time() - self._last_tick_cpu) * 1000,
            )
            self._do_estop(now)
            self._error_msg = LOOP_HELD_UP.format(gap_s)
            self._publish(force=True)
            return True
        return False

    def _tick(self, now: float) -> None:
        t0 = time.perf_counter()
        prev_tick = self._last_tick
        ticked_once = self._ticked_once
        period_ms = self._period() * 1000
        gap_ms = (now - prev_tick) * 1000 - period_ms
        if self._thread is not None and gap_ms > STALL_LOG_MS and self._ticked_once:
            log.warning("worker stall: tick %.0f ms late (state=%s)", gap_ms, self._state.value)
            self._metrics["max_tick_late_ms"] = round(
                max(gap_ms, self._metrics.get("max_tick_late_ms") or 0.0), 1
            )
        self._ticked_once = True
        self._last_tick = now
        self._last_tick_cpu = time.thread_time()
        self._late_ms = max(0.0, gap_ms)
        self._poll_background(now)
        self._check_client_gone(now)
        self._watch_camera(now)
        self._watch_extra_cameras(now)
        if self._hw_connected and self._state in MONITORED:
            lead = {} if self._leader_missing else self.leader.read_positions()
            self._trip_control_timeout(time.perf_counter())
            foll: Positions | None = None
            if self._state == State.TELEOP:
                self._teleop_step(now, lead)
            elif self._state == State.PARKING:
                foll = self._parking_step(now)
            elif self._state == State.POLICY:
                self._policy_step(now)
            elif self._state == State.REPLAY:
                self._replay_step(now)
            elif self._state in REC_STATES:
                foll = self._record_step(now, lead)
            observed = self._state == State.RECORDING and foll is not None
            if foll is None:
                prev_foll = self._joints.get("follower")
                if not self._hw_connected:
                    foll = {}
                elif (
                    not prev_foll
                    or time.perf_counter() - self._last_publish >= PUBLISH_MIN_INTERVAL_S
                ):
                    foll = self.follower.read_positions()
                else:
                    foll = prev_foll
            self._joints = {"follower": foll, **({"leader": lead} if lead else {})}
            defer_health = observed and self._rec is not None and self._rec.every > 1
            if self._hw_connected and now >= self._next_health and not defer_health:
                arms = self._arms()
                step = (self.device.loop.health_every_n / self.device.loop.teleop_hz) / len(arms)
                self._next_health = now + step
                self._health_check()
        self._tick_stamps.append(now)
        self._next_t = max(self._next_t + self._period(), time.perf_counter())
        self._publish()
        # after the publish: it is the dearest part of a tick, and the metric must show it
        tick_ms = (time.perf_counter() - t0) * 1000
        self._tick_ms.append(tick_ms)
        dt_ms = (now - prev_tick) * 1000 if ticked_once else None
        self._bench_ring.record(now, dt_ms, tick_ms, period_ms, self._state.value, self._phase)

    # ------------------------------------------------------------------ commands

    def _drain(self) -> None:
        while True:
            self._process_fast()  # an e-stop must not wait behind a queue of slow commands
            try:
                cmd, fut = self._queue.get_nowait()
            except queue.Empty:
                return
            if not fut.set_running_or_notify_cancel():
                name = "apply_settings" if isinstance(cmd, _ApplySettings) else cmd.type.value
                log.warning("command %s was cancelled by its caller; skipped", name)
                continue
            if isinstance(cmd, _ApplySettings):
                try:
                    self._apply_settings_now(cmd.device, cmd.keys)
                except Exception as exc:  # noqa: BLE001
                    if not fut.done():
                        fut.set_exception(exc)
                else:
                    if not fut.done():
                        fut.set_result(None)
                continue
            t_cmd = time.perf_counter()
            if (
                cmd.type not in (CommandType.STOP, CommandType.ESTOP)
                and self._thread is not None
                and (t_cmd - self._last_tick) * 1000 > self.safety.worker_tick_timeout_ms
                and not self._loading()
            ):
                _resolve(fut, self._err(cmd, ErrorCode.BUSY, "The control worker is unresponsive."))
                continue
            if cmd.type not in MOTION_COMMANDS:
                self._command_since = t_cmd
            moving = self._state in MOTION_STATES  # the arm is being driven while this runs
            self._motion_from = None
            try:
                result = self._handle(cmd)
                started, self._motion_from = self._motion_from or t_cmd, None
                if self._expired_motion_start(cmd, started):
                    result = self._err(cmd, ErrorCode.BUSY, "The control worker was unresponsive.")
            except Exception as exc:  # noqa: BLE001
                log.exception("command %s failed", cmd.type.value)
                result = ErrorMsg(
                    id=cmd.id, cmd=cmd.type.value, code=ErrorCode.INTERNAL, message=str(exc)
                )
                self._fail_guarded(exc)
            finally:
                self._motion_from = None  # never carried over to the next command
                took_ms = (time.perf_counter() - t_cmd) * 1000
                if took_ms > STALL_LOG_MS:
                    # slow by design (e.g. connect: camera warm-up ~1.3 s); not a stall
                    log.info("command %s took %.0f ms", cmd.type.value, took_ms)
                if not moving or self._state not in MOTION_STATES:
                    # Idle ticks are slower, so a command that starts the motion begins with a fresh
                    # control clock. While the arm moved, a gap is a real control gap.
                    self._last_tick = time.perf_counter() - self._period()
                    self._last_tick_cpu = time.thread_time()
                self._command_since = None  # only after the tick clock is current again
            try:
                self._publish(force=True)
            finally:
                self._release_opening()  # a dataset being opened is now in the published status
                _resolve(fut, result)

    def _ack(self, cmd: Command) -> Ack:
        return Ack(id=cmd.id, cmd=cmd.type.value)

    def _err(self, cmd: Command, code: ErrorCode, message: str = "") -> ErrorMsg:
        return ErrorMsg(id=cmd.id, cmd=cmd.type.value, code=code, message=message)

    def _handle(self, cmd: Command) -> Result:
        if "assistant" not in cmd.args:
            if cmd.type is CommandType.SIM_SCENE and isinstance(
                cmd.args.get("keep"), scenefile.SceneFile
            ):
                return self._keep_scene(cmd)
            if cmd.type in (CommandType.CONNECT, CommandType.DISCONNECT, CommandType.SIM_SCENE):
                self._assisted.withdraw()
            return self._carry_out(cmd)
        if not self.device.is_sim:
            return self._err(cmd, ErrorCode.UNSUPPORTED, assisted.ONLY_SIM)
        if cmd.type in (CommandType.CONNECT, CommandType.DISCONNECT, CommandType.SIM_SCENE):
            if why := self.assistant_environment_refusal():
                return self._err(cmd, ErrorCode.UNSUPPORTED, why)
        panel = self._assisted.panel  # read first: it may close from here on
        why = self._assisted.refusal(
            cmd.type,
            cmd.args,
            state=self._state,
            stops=self._stops,
            clients=self._clients,
            now=time.perf_counter(),
        )
        if why is not None:
            return self._err(cmd, ErrorCode.BUSY, why)
        result = self._carry_out(cmd)
        if isinstance(result, Ack) and self._state in MOTION_STATES:
            self._assisted.begin(cmd.args["assistant"], self._stops, panel)
        return result

    def _carry_out(self, cmd: Command) -> Result:
        t = cmd.type
        if not is_allowed(self._state, t):
            return self._err(cmd, ErrorCode.BUSY, f"state={self._state.value}")

        if t in (CommandType.RECORD_NEXT, CommandType.RECORD_RERECORD, CommandType.RECORD_STOP):
            if (
                "expected_phase_token" in cmd.args
                and cmd.args["expected_phase_token"] != self._record_phase_token()
            ):
                return self._err(cmd, ErrorCode.STALE_PHASE, "Recording phase changed.")

        if self._leader_missing and t in (CommandType.TELEOP_START, CommandType.RECORD_START):
            return self._err(cmd, ErrorCode.BUSY, "The leader arm is not connected.")
        if t == CommandType.CONNECT:
            without_leader = (
                self.device.is_sim
                and self.device.teleop.type != "mock"
                and ("assistant" in cmd.args or cmd.args.get("without_leader") is True)
            )
            connected = (
                self._do_connect(without_leader=True) if without_leader else self._do_connect()
            )
            if connected is False:
                return self._err(cmd, ErrorCode.CANCELLED, "Connect was stopped.")
            return self._ack(cmd)
        if t == CommandType.DISCONNECT:
            if cmd.args.get("park"):
                if self._state != State.IDLE:
                    # After ESTOP/ERROR the arm must not move on its own: disconnect directly.
                    return self._err(
                        cmd,
                        ErrorCode.BUSY,
                        f"park-and-disconnect only from IDLE (state={self._state.value})",
                    )
                return self._start_rest_move(cmd, then="disconnect")
            if self.device.is_sim and cmd.args.get("undo_release") is True:
                leader_connected = (
                    self._state in (State.IDLE, State.TELEOP)
                    and self._hw_connected
                    and not self._leader_missing
                )
                self._do_disconnect()
                return ReleasedForUndo(
                    id=cmd.id, cmd=cmd.type.value, leader_connected=leader_connected
                )
            self._do_disconnect()
            return self._ack(cmd)
        if t == CommandType.TELEOP_START:
            self._start_teleop()
            return self._ack(cmd)
        if t == CommandType.REST_SAVE:
            return self._rest_save(cmd)
        if t == CommandType.REST_GO:
            return self._start_rest_move(cmd, then="idle")
        if t == CommandType.PARK:
            return self._start_rest_move(cmd, then="disconnect")
        if t == CommandType.POLICY_HOME:
            return self._policy_home(cmd)
        if t == CommandType.POLICY_START:
            return self._policy_start(cmd)
        if t == CommandType.REPLAY_HOME:
            return self._replay_home(cmd)
        if t == CommandType.REPLAY_START:
            return self._replay_start(cmd)
        if t == CommandType.SIM_PLAY:
            return self._sim_play(cmd)
        if t == CommandType.ASSISTANT_ALLOW:
            return self._assistant_allow(cmd)
        if t == CommandType.ESTOP_RESET:
            problem = self._do_estop_reset()
            return self._err(cmd, ErrorCode.BUSY, problem) if problem else self._ack(cmd)
        if t == CommandType.CALIB_WRITE:
            which = cmd.args.get("arm", "both")
            if which not in ("follower", "leader", "both"):
                return self._err(cmd, ErrorCode.RANGE, "arm must be follower, leader or both")
            if not self._hw_connected:
                return self._err(cmd, ErrorCode.BUSY, "hardware not connected")
            if which in ("follower", "both"):
                # Motor settings can only be written with torque off. The arm goes limp here.
                try:
                    self.follower.torque(False)
                    self._torque = False
                except Exception as exc:  # noqa: BLE001
                    return self._err(cmd, ErrorCode.INTERNAL, f"could not release torque: {exc}")
            for role, backend, _ in self._arms():
                if which in (role, "both"):
                    backend.write_calibration()
            # re-run the whole connect checks against the corrected motors
            if self._state == State.IDLE:
                self._cleanup_hw()
                self._set_state(State.DISCONNECTED)
            self._do_connect()
            return self._ack(cmd)
        if t == CommandType.PREVIEW_SET:
            return self._preview_set(cmd)
        if t == CommandType.SIM_GRIPPER:
            return self._sim_gripper(cmd)
        if t == CommandType.SIM_SCENE:
            return self._sim_scene(cmd)
        if t == CommandType.SIM_RESET:
            return self._sim_reset(cmd)
        if t == CommandType.SIM_JOINTS:
            return self._sim_joints(cmd)
        if t == CommandType.SIM_LEADER:
            return self._sim_leader(cmd)
        if t == CommandType.CAMERA_RECONNECT:
            return self._camera_reconnect(cmd)
        if t == CommandType.RECORD_START:
            return self._record_start(cmd)
        if t == CommandType.RECORD_NEXT:
            return self._record_next(cmd)
        if t == CommandType.RECORD_RERECORD:
            return self._record_rerecord(cmd)
        if t == CommandType.RECORD_STOP:
            return self._record_stop(cmd)
        return self._err(cmd, ErrorCode.UNSUPPORTED, "not implemented yet")

    # ------------------------------------------------------------------ operations

    def _set_state(self, dst: State) -> None:
        check_transition(self._state, dst)
        if dst != self._state:
            log.info("state %s -> %s", self._state.value, dst.value)
        if dst != self._state:
            self._tick_stamps.clear()  # Hz must describe the current mode, not a blend
            self._percentiles_at = 0.0  # and so must the p99 values
        run = self._policy or self._replay
        if self._policy is not None and dst != State.POLICY:
            self._close_policy(dst)
        if self._replay is not None and dst != State.REPLAY:
            self._close_replay(dst)
        if dst != State.IDLE:
            self._replay_homing = self._replay_homed = None
            self._scene_asked = None  # from now on the arm may push the objects away
        if dst not in MOTION_STATES:
            resets = getattr(self.follower, "scene_resets", 0)
            self._assisted.finish(dst, self._stops, run and run.problem, resets)
            self._move = None
            self._phase = None
            self._limit_hits = set()
        self._state = dst
        if dst != State.RECORDING:
            self._end_collecting()
            if self._rec is None or not self._rec.held:
                self._take_preview = None
        self._apply_preview()
        self._next_t = 0.0  # run a tick right away with the new period

    def _to_error(self, hint: FailureHint, message: str) -> None:
        log.error("ERROR %s: %s", hint.value, message)
        self._failure_hint = hint
        self._error_msg = message
        if self._state != State.ERROR and is_valid_transition(self._state, State.ERROR):
            self._set_state(State.ERROR)

    def _arms(self) -> tuple[tuple[str, ArmBackend, ArmConfig], ...]:
        """The arms in use. A simulated arm may do without its leader (``_leader_missing``)."""
        follower = ("follower", self.follower, self.device.robot)
        if self._leader_missing:
            return (follower,)
        return (follower, ("leader", self.leader, self.device.teleop))

    def _not_plugged_in(self) -> list[str]:
        """The arms of the device whose USB adapter is not there (never opens a port)."""
        arms = {"follower": self.device.robot, "leader": self.device.teleop}
        real = {role: cfg.port for role, cfg in arms.items() if cfg.type not in ("mock", "sim")}
        try:
            return [role for role, port in real.items() if not serialports.present(port)]
        except Exception as exc:  # noqa: BLE001 - the caller goes on with what it knows
            log.warning("checking the USB adapters failed: %s", exc)
            return []

    def _loading(self) -> bool:
        """The recording libraries are being imported and no arm is open: the loop may be held
        up for longer than the control timeout without anything being wrong."""
        return (
            self._preload is not None
            and self._preload.running()
            and self._state in (State.DISCONNECTED, State.CONNECTING)
        )

    def _wait_for_recorder(self) -> bool:
        """Wait for the background load while nothing is open yet. False if STOP or E-STOP
        arrived meanwhile: the connect is then given up, and they are answered at once."""
        if self._preload is None:
            return True
        self._publish(force=True)  # "Connecting" is on screen while this waits
        self._preload.start()
        while not self._preload.wait(0.02):
            if self._fast or self._quit.is_set():
                return False
        return not self._fast

    def assistant_environment_refusal(self) -> str | None:
        """A connected physical leader is for a person to release."""
        if self.device.teleop.type != "mock" and self._hw_connected and not self._leader_missing:
            return "A person must connect or release the real leader."
        return None

    def _do_connect(self, *, without_leader: bool = False) -> bool:
        """False if a STOP or E-STOP gave the connect up before any hardware was opened."""
        if self._hw_connected:  # reconnect after ERROR(calib_mismatch)
            self._cleanup_hw()
        self._leader_missing = False
        self._set_state(State.CONNECTING)
        self._health_filter.reset()
        self._health_at.clear()
        self._temp.clear()
        self._voltage.clear()
        self._replay_end = None
        self._failure_hint = None
        self._error_msg = None
        self._warning = None
        self._hold_failed = False
        self._record_note = None
        self._calib = {}
        if not self._wait_for_recorder():
            self._set_state(State.DISCONNECTED)
            return False
        # Nothing can fall or break in the simulation, and the panel can move its arm.
        self._leader_missing = self.device.is_sim and (
            without_leader or "leader" in self._not_plugged_in()
        )
        if self._leader_missing:
            log.info("the simulated arm connects without its leader")
        try:
            # The leader first: configuring the follower releases its torque for a moment, so an
            # arm in the air sags a little. With the leader missing that must not happen, or each
            # press of Connect would lower a holding follower another step.
            for role, arm, _ in reversed(self._arms()):  # noqa: B007 - named when it fails
                arm.connect()
            self._hw_connected = True
        except Exception as exc:  # noqa: BLE001
            # e.g. the leader is unplugged while the follower still holds from an earlier fault
            self._cleanup_hw(keep_follower_torque=True)
            if self._scene_unusable(exc):  # nothing was started: another one can be chosen now
                self._warning = self._scene_warning = str(exc)
                self._set_state(State.DISCONNECTED)
            elif self.device.is_sim and (arm is self.follower or self.device.teleop.type == "mock"):
                self._to_error(FailureHint.SIM_LOST, self._simulation_stopped(exc))
            elif role in (missing := self._not_plugged_in()):
                self._to_error(FailureHint.ARM_MISSING, _missing_msg(missing))
            else:
                self._to_error(FailureHint.LINK_LOST, f"Could not connect: {exc}")
            return True
        self._open_extra_cameras()
        if self._overview is not None:
            try:
                self._overview.connect()
                self._overview_ok = True
            except Exception as exc:  # noqa: BLE001 - an optional preview must not stop the arm
                log.warning("table preview could not open: %s", exc)
        if self.camera is not None and self._camera_is_leaked():
            self._camera_problem = "Camera is still busy from an earlier reconnect."
            self._warning = self._camera_problem
        elif self.camera is not None:
            try:
                self.camera.connect()
                self._camera_ok = True
            except Exception as exc:  # noqa: BLE001
                self._camera_ok = False
                name = "recorded view" if self.device.is_sim else "camera"
                self._camera_problem = f"Could not open {name}: {exc}"
                self._warning = self._camera_problem
                log.warning("camera connect failed: %s", exc)

        self._apply_preview()
        self._preview_enc.attach(self._selected_preview_camera())

        if not self._check_voltages():
            return True
        if not self._check_calibration():
            return True
        jump = getattr(self.follower, "connect_jump_raw", None)
        if jump is not None:
            self._metrics["connect_jump_raw"] = float(jump)
        self._limits = self.follower.joint_limits(self.safety.joint_margin_deg)
        self._torque = True  # a matching follower is configured with torque on, holding in place
        self._set_state(State.IDLE)
        return True

    def _sim_leader(self, cmd: Command) -> Result:
        """Connect the leader that was missing. The simulation goes on, with everything in it."""
        if not self._leader_missing:
            why = "Only a simulated arm that was connected without its leader arm can get it later."
            return self._err(cmd, ErrorCode.UNSUPPORTED, why)
        if "leader" in self._not_plugged_in():
            return self._err(
                cmd, ErrorCode.BUSY, "The leader arm was not found. Plug in its USB cable."
            )
        try:
            self.leader.connect()
        except Exception as exc:  # noqa: BLE001
            log.warning("connecting the leader later failed: %s", exc)
            try:
                self.leader.disconnect(torque_off=True)
            except Exception as closing:  # noqa: BLE001
                log.warning("closing the leader failed: %s", closing)
            why = " ".join(str(exc).split())
            return self._err(cmd, ErrorCode.INTERNAL, f"Could not connect the leader arm: {why}")
        self._leader_missing = False
        if self._check_voltages():  # the same checks as at `connect`; they say what is wrong
            self._check_calibration()
        return self._ack(cmd)

    def _check_voltages(self) -> bool:
        """Sanity-check supply voltages: catches swapped ports (follower 12 V vs leader 5 V)."""
        ranges = {role: cfg.expected_voltage for role, _, cfg in self._arms()}
        for role, arm, cfg in self._arms():
            h = arm.read_health()
            self._voltage[role] = h.voltage_v
            self._temp[role] = h.temperature_c
            self._health_at[role] = time.perf_counter()
            lo, hi = cfg.expected_voltage
            if lo <= h.voltage_v <= hi:
                continue
            other = "leader" if role == "follower" else "follower"
            olo, ohi = ranges[other]
            if olo <= h.voltage_v <= ohi:
                msg = (
                    f"Read {h.voltage_v:.1f} V on the {role} port (the {other} range). "
                    "The ports may be swapped; check the ports in your device file "
                    "(armlab doctor)."
                )
                hint = FailureHint.PORT_SWAP
            elif h.voltage_v < lo:
                msg = f"{role} voltage is {h.voltage_v:.1f} V, expected {lo:.1f}-{hi:.1f} V."
                hint = FailureHint.UNDERVOLT
            else:
                msg = (
                    f"{role} voltage is {h.voltage_v:.1f} V, "
                    f"above the expected range ({lo:.1f}-{hi:.1f} V)."
                )
                hint = FailureHint.PORT_SWAP
            if self.device.is_sim and (role == "follower" or cfg.type == "mock"):
                msg = (
                    f"Simulation {role} voltage is {h.voltage_v:.1f} V, "
                    f"expected {lo:.1f}-{hi:.1f} V. Check the device voltage settings."
                )
            self._cleanup_hw()
            self._to_error(hint, msg)
            return False
        ev = self._confirmed_stop_event()
        if ev is not None:  # still too hot (or too weak) as the arm comes back: torque stays off
            cut = True
            try:
                self.follower.torque(False)  # not left to the disconnect setting
            except Exception:  # noqa: BLE001
                log.exception("connect: torque off failed")
                cut = False
            self._torque = False if cut else None
            self._cleanup_hw()
            note = "" if cut else " Torque could not be cut: cut the power."
            self._to_error(ev.hint, ev.message + note)
            return False
        return True

    def _confirmed_stop_event(self) -> SafetyEvent | None:
        """A stop-level health event that a second reading repeats (one corrupted reading must
        not block a connect, see HealthFilter), or None. The same cause has to repeat."""
        for role, arm, _ in self._arms():
            first: dict[FailureHint, SafetyEvent] = {}
            for attempt in range(2):
                h = arm.read_health()
                self._temp[role] = h.temperature_c
                stops = {e.hint: e for e in evaluate(role, h, self.safety) if e.level == "stop"}
                if not stops:
                    break
                if attempt == 0:
                    first = stops
                else:
                    for hint, ev in stops.items():
                        if hint in first:
                            return ev
        return None

    def _check_calibration(self) -> bool:
        ok = True
        for role, arm, _ in self._arms():
            info = arm.calibration()
            self._calib[role] = CalibrationStatus(
                id=info.calibration_id,
                match=info.match,
                sha256=info.sha256,
                diff={j: {f: list(v) for f, v in d.items()} for j, d in info.diff.items()},
            )
            ok = ok and info.match
        if not ok:
            missing = [f"{r} ({c.id})" for r, c in self._calib.items() if c.sha256 is None]
            bad = [r for r, c in self._calib.items() if c.match is False and c.sha256 is not None]
            parts = []
            if missing:
                parts.append(
                    "Calibration file not found: " + ", ".join(missing) + ". "
                    "check id and calibration_dir in your device file (armlab doctor)"
                )
            if bad:
                parts.append(f"Calibration file does not match the motor values ({', '.join(bad)})")
            self._to_error(FailureHint.CALIB_MISMATCH, "; ".join(parts) + ".")
        return ok

    def _do_disconnect(self) -> None:
        self._cleanup_hw()
        self._set_state(State.DISCONNECTED)
        self._failure_hint = None
        self._error_msg = None

    def _extra_camera_keys(self) -> list[str]:
        """Every configured camera but the primary one, which the worker opens itself."""
        if not hasattr(self.follower, "open_extra_camera"):
            return []
        return list(self.device.cameras)[1:]

    def _open_extra_cameras(self) -> None:
        """A failure here is reported by name; the arms stay usable, and it is tried again."""
        failed = self._extras.open(self._extra_camera_keys(), time.perf_counter())
        for key, why in failed.items():
            log.warning("camera %s could not be opened: %s", key, why)
        if failed:
            names = ", ".join(repr(k) for k in failed)
            self._warning = f"Could not open camera {names}: {'; '.join(failed.values())}"
        # Also those that did not open: their pictures come when they do.
        shown = {key: self.follower.extra_camera(key) for key in self._extra_camera_keys()}
        if self.device.is_sim and self.camera is not None:
            # Its own pictures too: the primary preview may show the table instead.
            shown[next(iter(self.device.cameras))] = self.camera
        self._extra_previews.attach(shown)

    def _camera_is_leaked(self) -> bool:
        """A reconnect or close outlived its join timeout and may still be inside the camera:
        closing (or reopening) the camera now would race with it."""
        return self._camera_leaked is not None and self._camera_leaked.is_alive()

    def _cleanup_hw(self, *, keep_follower_torque: bool = False) -> None:
        """Release the hardware. ``keep_follower_torque`` is for a connection that failed: the
        follower, if it can still be reached, keeps holding where it is instead of falling."""
        if self._camera_job is not None:  # never close the camera while it is being opened
            self._camera_job.join(CAMERA_JOIN_TIMEOUT_S)
            if self._camera_job.is_alive():
                log.error("camera reconnect still running at disconnect: leaked, camera not closed")
                self._camera_leaked = self._camera_job
            self._camera_job = None
        if not self._camera_is_leaked():
            self._camera_leaked = None
        self._release_failed = self._camera_is_leaked()
        self._camera_failures = 0
        self._camera_retry_at = 0.0
        self._comm_errors.clear()
        self._overview_ok = False
        if self._overview is not None:
            try:
                self._overview.disconnect()
            except Exception as exc:  # noqa: BLE001 - the sim process is released below
                log.warning("table preview disconnect failed: %s", exc)
        for _, arm, cfg in self._arms():
            try:
                torque_off = True
                if arm is self.follower:
                    torque_off = cfg.disable_torque_on_disconnect and not keep_follower_torque
                arm.disconnect(torque_off=torque_off)
            except Exception as exc:  # noqa: BLE001
                self._release_failed = True
                log.warning("disconnect failed: %s", exc)
        self._camera_ok = False  # snapshot requests stop before the camera goes away
        self._preview_enc.attach(None)  # stop peeking before the camera goes away
        self._extra_previews.attach({})
        if not self._extras.close(EXTRA_CLOSE_TIMEOUT_S):
            self._release_failed = True
        if self.camera is not None and not self._camera_is_leaked():
            self._close_primary_camera()
        self._hw_connected = False
        self._camera_ok = False
        self._camera_problem = None
        self._joints = {}
        self._health_arm_idx = 0
        self._health_warnings = {}
        self._torque = None

    def _close_primary_camera(self) -> None:
        """On a thread of its own: a driver that hangs must not hold up Disconnect for ever."""
        camera, failed = self.camera, []
        assert camera is not None

        def close() -> None:
            try:
                camera.disconnect()
            except Exception as exc:  # noqa: BLE001
                failed.append(exc)

        job = threading.Thread(target=close, name="camera-close", daemon=True)
        job.start()
        job.join(EXTRA_CLOSE_TIMEOUT_S)
        if job.is_alive():
            log.error("the camera did not close within %.0f s", EXTRA_CLOSE_TIMEOUT_S)
            self._camera_leaked = job
            self._release_failed = True
        elif failed:
            self._release_failed = True
            log.warning("camera disconnect failed: %s", failed[0])

    def _do_stop(self) -> None:
        """Hold position, keep torque on, leave the current job.

        If the arm cannot be held, the panel is locked the way E-STOP does it (torque stays on),
        so a failed hold can never leave the follower chasing the leader."""
        if self._state not in FAST_STATES:
            return
        if self._hw_connected and not self._hold_follower("stop"):
            recording = self._state == State.RECORDING
            self._latch_estop()
            self._abort_recording_safely("stop", recording)
            raise RuntimeError(HOLD_FAILED)
        if self._state in REC_STATES:
            self._abort_recording("stop")
        else:
            self._set_state(State.IDLE)

    def _hold_follower(self, why: str) -> bool:
        """Hold the follower where it is; False if the hardware did not confirm it."""
        try:
            self.follower.hold()
        except Exception:  # noqa: BLE001
            log.exception("%s: hardware hold failed", why)
            self._hold_failed = True
            return False
        self._hold_failed = False
        return True

    def _latch_estop(self) -> None:
        if self._state not in (State.DISCONNECTED, State.ESTOP) and is_valid_transition(
            self._state, State.ESTOP
        ):
            self._set_state(State.ESTOP)

    def _latched(self) -> bool:
        """ESTOP / ERROR: the arm was held on the way in and no goal is written any more."""
        return self._state in (State.ESTOP, State.ERROR)

    def _abort_recording_safely(
        self, why: str, recording: bool, *, discard_empty: bool = False
    ) -> None:
        """Abort the recording after the arm is already safe; a failure here is only logged.
        ``recording``: whether an episode was being recorded before the state was latched."""
        if self._rec is None:
            return
        try:
            self._abort_recording(
                why, change_state=False, recording=recording, discard_empty=discard_empty
            )
        except Exception:  # noqa: BLE001
            log.exception("aborting the recording (%s) failed", why)

    def _do_estop(self, t0: float) -> str | None:
        """Hold + latch ESTOP. Torque stays on unless safety.estop_mode == torque_off.

        Once latched (ESTOP, or ERROR, which held the arm on the way in) nothing writes a new
        goal, so the follower keeps holding. Holding again would take a position that sagged a
        little under gravity as the new goal: pressing the emergency stop repeatedly lowered
        the arm step by step. A repeated press therefore leaves the goal alone, unless the
        earlier hold did not reach the arm: then it is tried again.

        Returns what the hardware did not confirm, or None."""
        latched = self._latched()
        recording = self._state == State.RECORDING
        problems: list[str] = []
        # Hold, cut torque and latch first; the recording is cleaned up last, in its own guard,
        # so a failing dataset call can never leave the state RECORDING with goals still written.
        if self._hw_connected:
            if (not latched or self._hold_failed) and not self._hold_follower("estop"):
                problems.append("the arm could not be held")
            if self.safety.estop_mode == "torque_off":
                try:  # even when the hold failed: this is the strongest stop there is
                    self.follower.torque(False)
                    self._torque = False
                except Exception:  # noqa: BLE001
                    log.exception("estop: torque off failed")
                    problems.append("torque could not be cut")
        self._latch_estop()
        self._abort_recording_safely("estop", recording)
        latency_ms = (time.perf_counter() - t0) * 1000
        self._metrics["estop_latency_ms"] = latency_ms
        log.warning("estop handled in %.1f ms (state=%s)", latency_ms, self._state.value)
        if problems:
            return "E-STOP is latched, but " + " and ".join(problems) + ". Cut the power."
        return None

    def _do_estop_reset(self) -> str | None:
        """Unlock; returns why it did not (the arm is still too hot or too weak)."""
        if self._hw_connected and (ev := self._confirmed_stop_event()) is not None:
            return f"cannot unlock yet: {ev.message}"  # torque stays as it is
        if not self._hw_connected:  # e.g. the cable was pulled while latched
            self._hold_failed = False
            self._failure_hint = None
            self._error_msg = None
            self._set_state(State.DISCONNECTED)
            return None
        if not self._hold_follower("estop reset"):
            return "cannot unlock: the arm could not be held"  # stays latched
        self.follower.torque(True)
        self._torque = True
        self._hold_failed = False
        self._failure_hint = None
        self._error_msg = None
        self._set_state(State.IDLE)
        return None

    # ------------------------------------------------------------------ safety

    def _health_check(self) -> None:
        arms = self._arms()
        role, arm, _ = arms[self._health_arm_idx % len(arms)]
        self._health_arm_idx += 1
        h = arm.read_health()
        now = time.perf_counter()
        self._voltage[role] = h.voltage_v
        self._temp[role] = h.temperature_c
        self._health_at[role] = now
        events, suspicious = self._health_filter.update(role, h, now)
        for text in suspicious:
            log.warning("suspicious health reading: %s", text)
        if suspicious:
            self._metrics["suspicious_readings"] = float(self._health_filter.suspicious_total)
        role_warnings: list[str] = []
        for ev in events:
            if ev.level == "stop":
                self._trip(ev)
                return
            role_warnings.append(ev.message)
        self._health_warnings[role] = role_warnings
        warnings = [w for r, _, _ in arms for w in self._health_warnings.get(r, ())]
        if self._rec is not None and self._rec.camera_note:
            warnings.append(self._rec.camera_note)
        elif camera := self._camera_trouble():
            warnings.append(camera)
        if self._record_note:
            warnings.append(self._record_note)
        self._warning = "; ".join(warnings) or None

    def _camera_trouble(self) -> str | None:
        """Why a camera needs attention while connected (None if all are fine or absent)."""
        primary = self._primary_camera_trouble()
        if primary or self.camera is None or not self._hw_connected or not self._camera_ok:
            return primary
        lost = self._rec is not None and self._rec.camera_note
        limit = OBS_MAX_FRAME_AGE_MS / 1000 if lost else CAMERA_SILENT_S
        silent = self._silent_extra_cameras(limit)
        if not silent or self._rec is not None:
            return _extra_camera_msg(silent) if silent else None
        why = [e for k in silent if (e := self._extras.error(k))]
        names = f"camera{'s' if len(silent) > 1 else ''} {', '.join(map(repr, silent))}"
        if why:
            return f"Could not open {names}: {'; '.join(why)}. Trying again; check the cable."
        return f"No frames from {names}: reopening. If this stays, check the cable."

    def _primary_camera_trouble(self) -> str | None:
        """The same for the primary camera only."""
        if self.camera is None or not self._hw_connected:
            return None
        if self._camera_problem:
            return self._camera_problem
        if not self._camera_ok:
            return None
        # After an episode was lost to the camera, report silence as soon as a recording would
        # fail again, not only after CAMERA_SILENT_S.
        lost = self._rec is not None and self._rec.camera_note
        limit = OBS_MAX_FRAME_AGE_MS / 1000 if lost else CAMERA_SILENT_S
        stamp = self.camera.latest_timestamp()
        if stamp is None or time.perf_counter() - stamp > limit:
            return (
                "Recorded view sends no frames: reconnecting."
                if self.device.is_sim
                else CAMERA_SILENT_MSG
            )
        return None

    def _extra_camera_ages(self) -> dict[str, float | None]:
        """Seconds since the newest capture of every camera but the primary one."""
        ages = getattr(self.follower, "camera_ages", None)
        if ages is None or not self._hw_connected:
            return {}
        try:
            all_ages = ages()
        except Exception:  # noqa: BLE001 - a status read must never break the control loop
            log.warning("reading camera ages failed", exc_info=True)
            all_ages = {}  # unknown is not fresh: every extra camera counts as silent
        primary = next(iter(self.device.cameras), None)
        return {k: all_ages.get(k) for k in self.device.cameras if k != primary}

    def _silent_extra_cameras(self, limit_s: float) -> list[str]:
        return [k for k, age in self._extra_camera_ages().items() if age is None or age > limit_s]

    def _camera_fresh(self) -> bool:
        """A recording observation would get a frame from every camera now."""
        if self.camera is None or not self._camera_ok:
            return False
        return not self._lost_cameras()

    def _lost_cameras(self) -> list[str]:
        """Cameras (all of them) that would not give a recording observation a frame now."""
        limit = OBS_MAX_FRAME_AGE_MS / 1000
        lost = []
        if self.camera is not None:
            stamp = self.camera.latest_timestamp()
            if stamp is None or time.perf_counter() - stamp > limit:
                lost.append(next(iter(self.device.cameras), "camera"))
        lost += self._silent_extra_cameras(limit)
        return lost

    def _camera_reconnect(self, cmd: Command) -> Result:
        """The panel's button: reopen what is silent now instead of waiting for the next retry (the
        primary camera if all of them deliver)."""
        if self.camera is None:
            return self._err(cmd, ErrorCode.RANGE, "no camera in the device file")
        if not self._hw_connected:
            return self._err(cmd, ErrorCode.BUSY, "hardware not connected")
        if self._state == State.RESETTING and self._phase != "ready":
            return self._err(cmd, ErrorCode.BUSY, "only between episodes")
        silent = self._silent_extra_cameras(OBS_MAX_FRAME_AGE_MS / 1000)
        self._extras.reopen(silent, time.perf_counter(), at_once=True)
        if not silent or self._primary_camera_trouble() is not None:
            self._camera_failures = 0
            self._start_camera_job()
        return self._ack(cmd)

    def _watch_extra_cameras(self, now: float) -> None:
        """Reopen the other cameras too, but by itself only without a recording: there the user
        decides when (``camera_reconnect``), so that no camera changes between two episodes."""
        self._extras.collect(now)
        if (
            self._hw_connected
            and self._rec is None
            and self._state not in (State.DISCONNECTED, State.CONNECTING, State.PARKING)
        ):
            self._extras.reopen(self._silent_extra_cameras(CAMERA_SILENT_S), now)

    def _watch_camera(self, now: float) -> None:
        """Collect a finished reconnect, or start one when the camera went silent.

        The arms keep working meanwhile: only the camera is touched, on its own thread. Nothing
        is reopened while frames are being recorded (that episode is discarded first)."""
        if self._camera_job is not None:
            if not self._camera_job.is_alive():
                self._finish_camera_job(now)
            return
        if (
            self.camera is None
            or not self._hw_connected
            or self._state in (State.DISCONNECTED, State.CONNECTING, State.PARKING)
            or self._phase in ("countdown", "recording")
            or now < self._camera_retry_at
            or self._primary_camera_trouble() is None
        ):
            return
        self._start_camera_job()

    def _start_camera_job(self) -> None:
        if self._camera_job is not None or self._camera_is_leaked():
            return
        if self._camera_ok:  # it was working until now
            self._metrics["camera_drops"] = (self._metrics.get("camera_drops") or 0.0) + 1
            log.warning("camera stopped delivering frames; reconnecting")
        self._camera_ok = False  # the recording camera is being reopened
        if self._preview_view == "recorded":
            self._preview_enc.attach(None)
        self._camera_problem = CAMERA_RECONNECTING_MSG
        self._camera_job_error = None
        self._camera_job = threading.Thread(
            target=self._reopen_camera, name="camera-reconnect", daemon=True
        )
        self._camera_job.start()

    def _reopen_camera(self) -> None:  # runs on the reconnect thread; touches only the camera
        assert self.camera is not None
        try:
            self.camera.disconnect()
        except Exception as exc:  # noqa: BLE001  (an unplugged camera may fail to close)
            log.debug("camera disconnect failed: %s", exc)
        try:
            self.camera.connect()
            self._wait_for_new_frame()
        except Exception as exc:  # noqa: BLE001
            self._camera_job_error = str(exc)

    def _finish_camera_job(self, now: float) -> None:
        self._camera_job = None
        error = self._camera_job_error
        if error is not None:
            wait = CAMERA_RETRY_S[min(self._camera_failures, len(CAMERA_RETRY_S) - 1)]
            self._camera_failures += 1
            self._camera_retry_at = now + wait
            self._camera_problem = (
                f"Could not open recorded view: {error}. Trying again."
                if self.device.is_sim
                else f"Could not open camera: {error}. Trying again; check its cable."
            )
            self._warning = self._camera_problem
            log.warning("camera reconnect failed (next try in %.0f s): %s", wait, error)
            return
        self._camera_failures = 0
        self._camera_retry_at = now + CAMERA_RETRY_S[0]
        self._camera_problem = None
        self._camera_ok = True
        self._apply_preview()
        if self._preview_view == "recorded":
            self._preview_enc.attach(self.camera)
        self._warning = None  # the next health check re-adds any arm warning
        if self._rec is not None:
            self._rec.camera_note = None
        log.info("camera reconnected")

    def _wait_for_new_frame(self) -> None:
        """Raise TimeoutError unless the capture timestamp moves within CAMERA_VERIFY_S
        (an opened but dead device keeps returning its first frame)."""
        assert self.camera is not None
        first = self.camera.latest_timestamp()
        end = time.perf_counter() + CAMERA_VERIFY_S
        while time.perf_counter() < end:
            stamp = self.camera.latest_timestamp()
            if first is None:
                first = stamp
            elif stamp is not None and stamp != first:
                return
            time.sleep(0.02)
        raise TimeoutError(f"no new frame within {CAMERA_VERIFY_S:.0f} s")

    def _trip(self, ev: SafetyEvent) -> None:
        """Stop-level safety event: hold, (overtemp: torque off), latch ERROR."""
        log.error("safety trip: %s", ev.message)
        latched = self._latched()
        recording = self._state == State.RECORDING
        # A persistent fault re-trips at every health check; once latched the arm is already held
        # (holding again would take a sagged position as the new goal).
        if not latched or self._hold_failed:  # a hold that never reached the arm is retried
            self._hold_follower("safety trip")
        if ev.hint == FailureHint.OVERTEMP and self._torque is not False:
            try:
                self.follower.torque(False)
                self._torque = False
            except Exception:  # noqa: BLE001
                log.exception("safety trip: torque off failed")
        self._to_error(ev.hint, ev.message)
        self._abort_recording_safely("safety", recording)

    def _port_gone(self) -> bool:
        """Is an arm's USB adapter missing from the system (cheap checks only)?"""
        for _, _, cfg in self._arms():
            if serialports.is_mock(cfg.port):
                continue
            if cfg.port.startswith("/dev/"):
                listed = None
            elif self._port_list is None:
                continue  # Windows: the port list is not known yet
            else:
                listed = self._port_list
            if not serialports.present(cfg.port, listed):
                return True
        return False

    def _bus_lost(self) -> bool:
        """Record a communication error; True when the bus counts as lost (see COMM_CONFIRM_N)."""
        now = time.perf_counter()
        window = max(COMM_CONFIRM_S, 3 * self._period())  # idle ticks are slower than control
        self._comm_errors.append(now)
        if not self._hw_connected or self._state not in MONITORED:
            return True  # mid-connect or already released: nothing to ride out
        recent = [t for t in self._comm_errors if now - t <= window]
        return len(recent) >= COMM_CONFIRM_N or self._port_gone()

    @staticmethod
    def _simulation_stopped(exc: Exception) -> str:
        return (
            "The simulation stopped. Unlock if needed, then press Connect to start a new one. "
            f"Details: {exc}"
        )

    def _scene_unusable(self, exc: Exception) -> bool:
        if not self.device.is_sim:
            return False
        from armlab.hw.sim import SceneUnusable

        return isinstance(exc, SceneUnusable)

    def _simulation_link_lost(self, exc: Exception) -> bool:
        if not self.device.is_sim or not _is_comm_error(exc):
            return False
        if self.device.teleop.type == "mock":
            return True
        from armlab.hw.sim import SimLost

        return isinstance(exc, SimLost)

    def _fail(self, exc: Exception) -> None:
        """Latch ERROR after an unexpected exception. Never raises: every step has its own guard,
        and the state is set before any dataset work."""
        if isinstance(exc, StreamingEncodeError) and self._rec is not None:
            self._streaming_failure(exc, "record")
            return
        comm = _is_comm_error(exc)
        sim_lost = self._simulation_link_lost(exc)
        latched = self._latched()
        recording = self._state == State.RECORDING
        if comm and not self._bus_lost():
            log.warning("bus error, holding and retrying: %r", exc)
            if self._hw_connected and not latched and not self._hold_follower("bus error"):
                # A hold that did not reach the arm must not leave the follower following: lock it
                # like a failed STOP (torque stays on) and say so.
                self._latch_estop()
                if sim_lost:
                    self._failure_hint = FailureHint.SIM_LOST
                    self._error_msg = self._simulation_stopped(exc)
                else:
                    self._error_msg = (
                        "A bus error left the arm without a confirmed hold: emergency stop is "
                        "latched (torque is on). Check the cable, then unlock."
                    )
                self._abort_recording_safely("bus error", recording)
            return
        log.error("worker error: %r", exc)
        if self._hw_connected:
            if not latched:
                self._hold_follower("worker failure")
            if comm:
                # The bus is gone (cable pulled / power cut): release everything so the ERROR
                # state does not retry a dead port every tick and "Connect" can start clean.
                # The follower's torque is left as it is: pulling the leader's cable must not
                # drop an arm in the air.
                try:
                    self._cleanup_hw(keep_follower_torque=True)
                except Exception:  # noqa: BLE001
                    log.exception("releasing the hardware after failure failed")
        if sim_lost:
            msg = self._simulation_stopped(exc)
        elif comm and self.device.is_sim:
            msg = (
                "Lost communication with the leader. Check the leader cable, then press Connect. "
                f"Details: {exc}"
            )
        elif comm:
            msg = (
                "Lost communication with the arms (a USB cable may be unplugged or power cut). "
                f"Check the cables, then press Connect. Details: {exc}"
            )
            if not self._hold_failed:
                msg = (
                    "Lost communication with the arms. The follower keeps holding its position "
                    "(torque on): support it, check the cables, then press Connect. "
                    f"Details: {exc}"
                )
        else:
            msg = f"Unexpected error: {exc}"
        try:
            self._to_error(FailureHint.SIM_LOST if sim_lost else FailureHint.LINK_LOST, msg)
        except Exception:  # noqa: BLE001
            log.exception("could not latch ERROR")
        self._abort_recording_safely("failure", recording)

    def _cleanup_on_exit(self) -> None:
        """On shutdown (SIGTERM/SIGINT): park to the rest pose when that is safe, then disconnect.

        Without a valid rest pose the arm is held and disconnected (it goes limp)."""
        # From here on a stop or an emergency stop also means: do not park.
        stopped = self._process_fast()
        if self._hw_connected and not self._latched():
            # First of all: closing a recording can take minutes.
            stopped = not self._hold_follower("exit") or stopped
        if self._rec is not None:
            stopped = self._close_recording_now() or stopped
        if not self._hw_connected:
            return
        try:
            may_move = self._state in {State.IDLE, State.PARKING} | MOTION_STATES
            if may_move and not stopped and self._rest_valid():
                self._blocking_park()
        except Exception:  # noqa: BLE001
            log.exception("park/hold on exit failed")
        self._cleanup_hw()

    def _blocking_park(self) -> None:
        start = self.follower.read_positions()
        target = self._rest.positions  # type: ignore[union-attr]
        dur = move_duration(start, target, self.safety.rest_speed, self.safety.rest_max_s)
        log.info("exit: parking to rest pose over %.1f s", dur)
        if self._state is not State.PARKING:  # the panel is still there and shows it
            self._set_state(State.IDLE)
            self._set_state(State.PARKING)
        self._phase = "parking"
        t0 = time.perf_counter()
        period = 1.0 / self.device.loop.teleop_hz
        while True:
            if self._process_fast():  # stop / e-stop pressed during the exit park: hold and quit
                log.warning("exit park aborted by stop/estop")
                break
            now = self._last_tick = time.perf_counter()
            self._publish()
            a = Move("parking", start, target, t0, dur, "disconnect").alpha(now)
            goal, _ = clip(lerp(start, target, a), self._limits)
            self.follower.write_goal(goal)
            if now - t0 > EXIT_PARK_TIMEOUT_S:
                break
            if now - t0 >= dur:
                pos = self.follower.read_positions()
                if max(abs(pos[j] - goal[j]) for j in goal if j in pos) <= SETTLE_TOLERANCE:
                    break
            time.sleep(period)

    # ------------------------------------------------------------------ motion (M3)

    def _rest_sha(self) -> str | None:
        c = self._calib.get("follower")
        return c.sha256 if c else None

    def _rest_valid(self) -> bool:
        return self._rest is not None and self._rest.valid_for(self._rest_sha())

    def _start_teleop(self) -> None:
        """Torque on in place, then ramp from the follower pose to the (moving) leader pose."""
        self.follower.torque(True)
        self._torque = True
        start = self.follower.read_positions()
        lead = self.leader.read_positions()
        dur = move_duration(start, lead, self.safety.approach_speed, self.safety.approach_max_s)
        self._set_state(State.TELEOP)
        # set after the state change (which clears motion state when leaving FAST_STATES)
        self._move = Move("approach", start, None, time.perf_counter(), dur, "follow")
        self._phase = "approach"
        log.info("teleop: approach ramp %.2f s", dur)

    def _teleop_step(self, now: float, lead: Positions) -> None:
        mv = self._move
        if mv is not None and mv.kind == "approach":
            goal = lerp(mv.start, lead, mv.alpha(now))
            if mv.done(now):
                self._move = None
                self._phase = "follow"
                log.info("teleop: following")
        else:
            goal = lead
        self._send(goal)

    def _parking_step(self, now: float) -> Positions | None:
        mv = self._move
        if mv is None or mv.target is None:
            self._set_state(State.IDLE)
            return None
        if mv.kind == "by_hand":
            self._by_hand_step(mv, now)
            return None
        self._send(lerp(mv.start, mv.target, mv.alpha(now)))
        if not mv.done(now):
            return None
        # The ramp is over; keep commanding the target until the follower has really arrived
        # (max_relative_target can make it lag) or the settle time runs out.
        target, _ = clip(mv.target, self._limits)
        pos = self.follower.read_positions()
        if self._trip_control_timeout(time.perf_counter()):
            return pos
        err = max((abs(pos[j] - target[j]) for j in target if j in pos), default=0.0)
        if err > SETTLE_TOLERANCE and now - mv.t0 < mv.duration + SETTLE_MAX_S:
            return pos
        if err > SETTLE_TOLERANCE:
            log.warning("rest pose not fully reached (max error %.1f)", err)
        then = mv.then
        log.info("move finished (then=%s)", then)
        if then == "disconnect":
            self.follower.torque(False)
            self._do_disconnect()
            return None
        self._set_state(State.IDLE)
        self._replay_homed = self._replay_homing
        if self._replay_homed is not None and err > NEAR_START:
            self._replay_end = ("problem", STUCK)
        return pos

    def _send(self, goal: Positions) -> Positions:
        clipped, hit = clip(goal, self._limits)
        if set(hit) != self._limit_hits:
            if hit:
                log.info("joint limit reached: %s", ", ".join(hit))
            self._limit_hits = set(hit)
        return self.follower.write_goal(clipped)  # what was sent (max_relative_target)

    def _rest_save(self, cmd: Command) -> Result:
        if self._rest_path is None:
            return self._err(cmd, ErrorCode.UNSUPPORTED, "no rest pose file configured")
        pos = self.follower.read_positions()
        if not pos:
            return self._err(cmd, ErrorCode.BUSY, "follower positions unavailable")
        try:
            safe, hit = clip(pos, self._limits)
        except ValueError as exc:  # a joint was not read as a number
            return self._err(cmd, ErrorCode.BUSY, f"follower positions unusable: {exc}")
        pose = RestPose(positions=safe, calibration_sha256=self._rest_sha())
        try:
            save_rest(self._rest_path, pose)
        except OSError as exc:  # unwritable config folder: refuse, do not fall into ERROR
            log.error("rest pose not saved: %s", exc)
            return self._err(cmd, ErrorCode.INTERNAL, f"could not write {self._rest_path}: {exc}")
        self._rest = pose
        log.info("rest pose saved to %s (clipped into safe range: %s)", self._rest_path, hit or "-")
        if hit:
            self._warning = (
                "Rest pose clipped to the safe range (within "
                f"{self.safety.joint_margin_deg:g}° of the calibration limit): {', '.join(hit)}"
            )
        return self._ack(cmd)

    def _start_rest_move(self, cmd: Command, *, then: str) -> Result:
        if not self._rest_valid():
            why = (
                "no rest pose saved"
                if self._rest is None
                else "rest pose was saved with another calibration"
            )
            return self._err(cmd, ErrorCode.RANGE, f"{why}; use rest_save first")
        self._start_move(self._rest.positions, "parking", then)  # type: ignore[union-attr]
        return self._ack(cmd)

    def _start_move(self, positions: Positions, phase: str, then: str) -> None:
        """Move slowly to a known pose: torque on in place, then a ramp."""
        self.follower.torque(True)
        self._torque = True
        start = self.follower.read_positions()
        target = dict(positions)
        dur = move_duration(start, target, self.safety.rest_speed, self.safety.rest_max_s)
        self._set_state(State.PARKING)
        self._move = Move("parking", start, target, time.perf_counter(), dur, then)
        self._phase = phase
        log.info("%s: moving over %.2f s (then=%s)", phase, dur, then)

    # ------------------------------------------------------------------ joint by joint

    def _movable(self) -> bool:
        """The joints can be moved from the panel: nothing can break, and nobody is hit."""
        return (self.device.is_sim or self.device.is_mock) and hasattr(
            self.follower, "goal_positions"
        )

    def _sim_joints(self, cmd: Command) -> Result:
        """Send joints of the simulated arm somewhere; asked again on the way, it goes on there."""
        if not self._movable():
            return self._err(cmd, ErrorCode.UNSUPPORTED, BY_HAND_ONLY)
        move = self._move
        if self._state == State.PARKING and (move is None or move.kind != "by_hand"):
            return self._err(cmd, ErrorCode.BUSY, "the arm is moving")
        if cmd.args.get("stops", self._stops) != self._stops:
            return self._err(cmd, ErrorCode.BUSY, "stopped before this command came")
        joints = cmd.args.get("joints")
        if not isinstance(joints, dict) or not joints or not joints.keys() <= self._limits.keys():
            return self._err(cmd, ErrorCode.RANGE, "joints must name joints of this arm")
        if not all(type(v) in (int, float) and math.isfinite(v) for v in joints.values()):
            return self._err(cmd, ErrorCode.RANGE, "each joint needs a number")
        wanted, _ = clip({j: float(v) for j, v in joints.items()}, self._limits)
        now = time.perf_counter()
        if self._state == State.PARKING and move is not None and move.target is not None:
            move.target, move.t0 = {**move.target, **wanted}, now
            return self._ack(cmd)
        if not self._torque:
            self.follower.hold()  # it was limp: an old goal says nothing about it
        self.follower.torque(True)
        self._torque = True
        # From where it was sent, not from where it is: the gripper goes on holding what it holds.
        start = self.follower.goal_positions()
        self._set_state(State.PARKING)
        self._move = Move("by_hand", start, wanted, now, 0.0, "idle")
        self._phase = "by_hand"
        return self._ack(cmd)

    def _by_hand_step(self, move: Move, now: float) -> None:
        assert move.target is not None
        goal = limit_step(move.start, move.target, BY_HAND_SPEED * self._period())
        self._send(goal)  # only what was asked for: the other joints keep their goals
        move.start = {**move.start, **goal}
        if goal != move.target:
            move.t0 = now
        elif now - move.t0 >= BY_HAND_REST_S:
            self._set_state(State.IDLE)

    # ------------------------------------------------------------------ a trained model

    def _start_target(self, model: RunnableModel | Recorded) -> Positions:
        return clip(model.start, self._limits)[0]  # a goal is clipped the same way

    def _at_start(self, model: RunnableModel | Recorded) -> bool:
        now = self._joints.get("follower") or {}
        return all(
            j in now and abs(now[j] - v) <= AT_START.get(j, AT_START_DEG)
            for j, v in self._start_target(model).items()
        )

    def _start_problem(self, model: RunnableModel) -> str | None:
        # The simulated arm has no calibration: its joints are exact, and nothing can break.
        if model.calibration and not self.device.is_sim and model.calibration != self._rest_sha():
            return "calibration"
        if self._camera_job is not None or not self._camera_fresh():
            return "camera"
        return None if self._at_start(model) else "not_at_start"

    def _ready_model(self, cmd: Command) -> RunnableModel | ErrorMsg:
        model = self._model
        if model is None:
            return self._err(cmd, ErrorCode.BUSY, "no model is loaded")
        if cmd.args.get("model") != model.id:
            return self._err(cmd, ErrorCode.RANGE, "another model is loaded")
        if cmd.args.get("stops", self._stops) != self._stops:
            return self._err(cmd, ErrorCode.BUSY, "stopped before this command came")
        status = model.client.status(time.perf_counter())
        if status.state != "ready":
            return self._err(
                cmd, ErrorCode.BUSY, status.message or f"the model is not ready ({status.state})"
            )
        return model

    def _policy_home(self, cmd: Command) -> Result:
        model = self._ready_model(cmd)
        if isinstance(model, ErrorMsg):
            return model
        if self._start_problem(model) == "calibration":
            return self._err(cmd, ErrorCode.BUSY, START_PROBLEMS["calibration"])
        self._start_move(model.start, "to_start", "idle")
        return self._ack(cmd)

    def _policy_start(self, cmd: Command) -> Result:
        model = self._ready_model(cmd)
        if isinstance(model, ErrorMsg):
            return model
        values = []
        for name, (low, high) in (("seconds", POLICY_SECONDS), ("look_every_s", POLICY_LOOK_S)):
            value = cmd.args.get(name)
            if isinstance(value, bool) or not isinstance(value, int | float):
                return self._err(cmd, ErrorCode.RANGE, f"{name} must be a number")
            if not low <= value <= high:  # NaN too
                return self._err(cmd, ErrorCode.RANGE, f"{name} must be {low:g} to {high:g}")
            values.append(float(value))
        trial, seed = cmd.args.get("trial"), cmd.args.get("seed")
        if trial is not None and getattr(self.follower, "scene_trying", False):
            return self._err(cmd, ErrorCode.BUSY, "Keep the scene or put it back before a round.")
        if trial is not None and not (isinstance(trial, str) and TRIAL.fullmatch(trial)):
            return self._err(cmd, ErrorCode.RANGE, "trial must be the id of a round and a number")
        if self._clients == 0:
            return self._err(cmd, ErrorCode.BUSY, "no panel is open to stop the arm")
        if seed is not None and (type(seed) is not int or seed != self._placed_seed()):
            return self._err(cmd, ErrorCode.BUSY, "the objects are not in their place yet")
        self.follower.torque(True)
        self._torque = True
        position = self.follower.read_positions()
        self._joints = {**self._joints, "follower": position}
        if problem := self._start_problem(model):
            return self._err(cmd, ErrorCode.BUSY, START_PROBLEMS[problem])
        run = PolicyRun(
            model,
            seconds=values[0],
            look_every_s=values[1],
            max_speed=self.safety.policy_max_speed,
            position=position,
            now=time.perf_counter(),
            trial=trial,
            scene_seed=getattr(self.follower, "scene_seed", None),
            scene_trying=bool(getattr(self.follower, "scene_trying", False)),
        )
        with self._lock:
            if self._model is not model:  # replaced this very moment
                return self._err(cmd, ErrorCode.BUSY, "another model is being loaded")
            self._policy = run
        self._policy_note = self._attempt = None
        if self._clients > 0:
            self._client_gone_at = None  # of a tab that left before this
        if trial is not None:
            self._assisted.allowed = False  # nobody else moves anything during a round
        self._set_state(State.POLICY)
        self._phase = run.phase
        log.info("model %s: run %s for %g s", model.name, run.id, run.seconds)
        return self._ack(cmd)

    def _policy_observation(self) -> dict:
        if self._camera_job is not None:
            raise TimeoutError("the camera is reconnecting")
        return self.follower.observe()

    def _policy_step(self, now: float) -> None:
        run = self._policy
        if run is None:  # should not happen
            self._do_stop()
            return
        goal = run.step(now, self._policy_observation)
        if self._trip_control_timeout(time.perf_counter()):
            return
        self._phase = run.phase
        if run.ended is not None:
            self._do_stop()
        elif goal is not None:
            run.sent(self._send(goal))

    def _close_policy(self, dst: State) -> None:
        """The run is over, whatever ended it: nothing the model still says counts any more."""
        with self._lock:
            run, self._policy = self._policy, None
        assert run is not None
        run.model.client.forget()
        how = run.ended or {State.IDLE: "stop", State.ESTOP: "estop"}.get(dst, "problem")
        seconds = round(run.elapsed(time.perf_counter()), 1)
        self._policy_note = run.problem
        if run.began is not None:
            self._attempt = {
                "attempt": run.id,
                "attempt_end": how,
                "attempt_s": seconds,
                "attempt_trial": run.trial,
                "attempt_seed": run.scene_seed,
                "attempt_by": self._assisted.moving,
                "attempt_trying": run.scene_trying,
            }
        log.info("model run %s ended after %.1f s: %s %s", run.id, seconds, how, run.problem or "")

    def _model_status(self, now: float) -> ModelStatus:
        model, status = self._model, None
        if model is not None:
            status = model.client.status(now)
        if model is None or status is None or status.state == "closed":
            return ModelStatus()
        connected = self._hw_connected and self._state is State.IDLE
        return ModelStatus(
            model=model.id,
            name=model.name,
            state=status.state,
            message=status.message or self._policy_note,
            device=status.device,
            answer_ms=status.answer_ms,
            at_start=self._hw_connected and self._at_start(model),
            start_problem=self._start_problem(model) if connected else None,
            **(self._attempt or {}),
        )

    # ------------------------------------------------------------------ a recorded episode

    def _can_replay(self) -> bool:
        return self.device.is_sim or self.device.is_mock

    def _ready_episode(self, cmd: Command) -> Recorded | ErrorMsg:
        if not self._can_replay():
            return self._err(cmd, ErrorCode.UNSUPPORTED, SIM_ONLY)
        episode = self._episode
        if episode is None:
            return self._err(cmd, ErrorCode.BUSY, "no episode is loaded")
        if cmd.args.get("replay") != episode.id:
            return self._err(cmd, ErrorCode.RANGE, "another episode is loaded")
        return episode

    def _at_episode_start(self, episode: Recorded) -> bool:
        """The arm is at the first pose, or went as close as it could and was not moved since: a
        first goal below the table was not reached in the recording either."""
        return self._at_start(episode) or (
            self._replay_homed == episode.id and self._start_error(episode) <= NEAR_START
        )

    def _start_error(self, episode: Recorded) -> float:
        now = self._joints.get("follower") or {}
        goal = self._start_target(episode)
        return max(abs(now[j] - v) if j in now else math.inf for j, v in goal.items())

    def _replay_home(self, cmd: Command) -> Result:
        episode = self._ready_episode(cmd)
        if isinstance(episode, ErrorMsg):
            return episode
        self._start_move(episode.start, "to_start", "idle")
        self._replay_homing, self._replay_end = episode.id, None
        return self._ack(cmd)

    def _replay_start(self, cmd: Command) -> Result:
        episode = self._ready_episode(cmd)
        if isinstance(episode, ErrorMsg):
            return episode
        if self._clients == 0:
            return self._err(cmd, ErrorCode.BUSY, "no panel is open to stop the arm")
        self.follower.torque(True)
        self._torque = True
        position = self.follower.read_positions()
        self._joints = {**self._joints, "follower": position}
        if not self._at_episode_start(episode):
            return self._err(cmd, ErrorCode.BUSY, "the arm is not where the episode began")
        # In another scene the place means nothing: only the arm moves.
        scene = self.device.is_sim and episode.seed is not None and self._same_scene(episode)
        with self._lock:
            if self._episode is not episode:  # replaced this very moment
                return self._err(cmd, ErrorCode.BUSY, "another episode is being loaded")
            self._replay = run = ReplayRun(
                episode,
                max_speed=self.safety.policy_max_speed,
                position=position,
                now=time.perf_counter(),
                ready=(lambda: self.follower.scene_ready) if scene else None,
                thing=self.follower.scene_objects[0] if scene else "",
            )
        self._replay_end, self._cube_moved = None, False
        self._client_gone_at = None  # of a tab that left before this
        self._set_state(State.REPLAY)
        self._phase = run.phase
        if scene:
            # Only now: on its way to the start the arm could have pushed the cube away.
            self.follower.reset_scene(episode.seed)
        log.info("replay of %s, episode %d", episode.dataset, episode.episode + 1)
        return self._ack(cmd)

    def _replay_step(self, now: float) -> None:
        run = self._replay
        if run is None:  # should not happen
            self._do_stop()
            return
        placing = run.began is None
        goal = run.step(now)
        self._phase = run.phase
        episode = run.recorded if isinstance(run.recorded, Recorded) else None
        if placing and run.began is not None and episode and self._same_scene(episode):
            seed = episode.seed
            self._cube_moved = seed is not None and self.follower.scene_seed != seed
        if run.ended is not None:
            self._do_stop()
        elif goal is not None:
            run.sent(self._send(goal))

    def _close_replay(self, dst: State) -> None:
        with self._lock:
            run, self._replay = self._replay, None
        assert run is not None
        how = run.ended or {State.IDLE: "stop", State.ESTOP: "estop"}.get(dst, "problem")
        if run.recorded is self._episode:
            self._replay_end = (how, run.problem)
        seconds = run.elapsed(time.perf_counter())
        log.info("replay ended after %.1f s: %s %s", seconds, how, run.problem or "")

    # ------------------------------------------------------------------ for AI apps

    def _assistant_allow(self, cmd: Command) -> Result:
        on = cmd.args.get("on")
        if not isinstance(on, bool):
            return self._err(cmd, ErrorCode.RANGE, "on must be true or false")
        if not on:
            self._assisted.withdraw()
            if self._assisted.moving is not None:
                self._do_stop()
            return self._ack(cmd)
        if not self.device.is_sim:
            return self._err(cmd, ErrorCode.UNSUPPORTED, assisted.ONLY_SIM)
        if self._state is State.ESTOP:
            return self._err(cmd, ErrorCode.BUSY, "unlock the arm first")
        self._assisted.allow()
        # Asked last: the tab can close at this very moment, or did while this waited in line.
        if self._clients == 0 or cmd.args.get("panel") != self._assisted.panel:
            self._assisted.allowed = False
            return self._err(cmd, ErrorCode.BUSY, "no panel is open to stop the arm")
        return self._ack(cmd)

    def _sim_play(self, cmd: Command) -> Result:
        """Play a movement that was worked out for how everything lies now."""
        plan = cmd.args.get("plan")
        if not isinstance(plan, Planned) or "assistant" not in cmd.args:  # from outside: only JSON
            return self._err(cmd, ErrorCode.RANGE, "only the agent itself can play a plan")
        if self._moved_since(plan):
            return self._err(cmd, ErrorCode.BUSY, assisted.MOVED)
        self.follower.torque(True)
        self._torque = True
        position = self.follower.read_positions()
        self._joints = {**self._joints, "follower": position}
        with self._lock:
            self._replay = run = ReplayRun(
                plan,
                max_speed=self.safety.policy_max_speed,
                position=position,
                now=time.perf_counter(),
            )
        self._client_gone_at = None  # of a tab that left before this
        self._set_state(State.REPLAY)
        self._phase = run.phase
        log.info("a planned movement of %.1f s", plan.seconds)
        return self._ack(cmd)

    def _moved_since(self, plan: Planned) -> bool:
        info, live = self.follower.scene_info(), self.follower.live_pose()
        if live is None or live["objects"].keys() != plan.objects.keys():
            return True
        if (info["scene_id"], info["gripper_turn"]) != (plan.scene_id, plan.gripper_turn):
            return True
        if self.follower.scene_resets != plan.resets:
            return True
        here = self.follower.read_positions()
        return any(
            abs(here[j] - v) > PLAN_JOINTS for j, v in zip(JOINTS, plan.goals[0], strict=True)
        ) or any(
            math.dist(live["objects"][name][:3], place[:3]) > PLAN_OBJECTS_M
            or replay.turned(live["objects"][name][3:], place[3:]) > PLAN_OBJECTS_DEG
            for name, place in plan.objects.items()
        )

    def _same_scene(self, episode: Recorded) -> bool:
        return self.device.is_sim and episode.scene in (None, self.follower.scene_name)

    def _replay_notes(self, episode: Recorded) -> list[str]:
        """What is not as it was in the recording."""
        if episode.source != "sim" or not self.device.is_sim:
            return ["no_objects"]
        if not self._same_scene(episode):
            return ["scene"]
        notes = []
        if self._hw_connected:  # the simulation says which scene it has once it runs
            here = self.follower.scene_info()
            if episode.scene_id != here["scene_id"]:
                notes.append("scene")
            if episode.gripper_turn != here["gripper_turn"]:
                notes.append("gripper")
        if episode.seed is None or self._cube_moved:
            notes.append("cube")
        return notes

    def _replay_status(self) -> ReplayStatus:
        episode = self._episode
        if episode is None:
            return ReplayStatus()
        ended, message = self._replay_end or (None, None)
        return ReplayStatus(
            id=episode.id,
            dataset=episode.dataset,
            dataset_id=episode.dataset_id,
            episode=episode.episode,
            seconds=round(episode.seconds, 3),
            source=episode.source,
            scene=episode.scene,
            at_start=self._hw_connected and self._at_episode_start(episode),
            notes=self._replay_notes(episode),
            ended=ended,
            message=message,
        )

    # ------------------------------------------------------------------ recording

    def _preview_set(self, cmd: Command) -> Result:
        """Any subset of mode, fps, width and simulation view/angle."""
        view = cmd.args.get("view", self._preview_view)
        if "view" in cmd.args:
            if not self.device.is_sim:
                return self._err(
                    cmd, ErrorCode.UNSUPPORTED, "Preview view selection is simulation only."
                )
            if view not in ("table", "recorded"):
                return self._err(cmd, ErrorCode.RANGE, "view must be table or recorded")
        angle = cmd.args.get("angle", self._preview_angle)
        if "angle" in cmd.args:
            if not self.device.is_sim:
                return self._err(
                    cmd, ErrorCode.UNSUPPORTED, "Preview angle selection is simulation only."
                )
            if angle not in ("behind", "side", "top"):
                return self._err(cmd, ErrorCode.RANGE, "angle must be behind, side or top")
        mode = cmd.args.get("mode", self._preview)
        fps = cmd.args.get("fps")
        width = cmd.args.get("width")
        if mode not in PREVIEW_MODES:
            return self._err(cmd, ErrorCode.RANGE, f"mode must be one of {PREVIEW_MODES}")
        if fps is not None and (
            isinstance(fps, bool)
            or not isinstance(fps, int | float)
            or not 0 < fps <= PREVIEW_MAX_FPS
        ):
            return self._err(cmd, ErrorCode.RANGE, f"fps must be in (0, {PREVIEW_MAX_FPS:g}]")
        widths = sorted({*PREVIEW_WIDTHS, self.device.preview.width})
        if width is not None and width not in widths:
            return self._err(cmd, ErrorCode.RANGE, f"width must be one of {widths}")
        self._preview_enc.configure(fps=fps, width=width)
        self._extra_previews.configure(
            fps=self._preview_enc.normal_fps, width=self._preview_enc.width
        )
        if view != self._preview_view:
            self._preview_view = view
            self._preview_enc.attach(self._selected_preview_camera())
        if angle != self._preview_angle:
            self._preview_angle = angle
            if hasattr(self.follower, "set_overview_angle"):
                self.follower.set_overview_angle(angle)
        self._preview = mode
        self._apply_preview()
        return self._ack(cmd)

    def _sim_gripper(self, cmd: Command) -> Result:
        """Turn the simulated gripper so that it looks like the leader's handle, and keep that."""
        if not hasattr(self.follower, "set_gripper_turn"):
            return self._err(cmd, ErrorCode.UNSUPPORTED, "Only a simulated gripper can be turned.")
        turn = cmd.args.get("turn")
        if type(turn) is not int or turn not in GRIPPER_TURNS:
            return self._err(cmd, ErrorCode.RANGE, f"turn must be one of {GRIPPER_TURNS}")
        if failed := self._save_sim(cmd, gripper_turn=turn):
            return failed
        self.follower.set_gripper_turn(turn)
        log.info("simulated gripper turned to %d degrees", turn)
        return self._ack(cmd)

    def _save_sim(self, cmd: Command, **changes: Any) -> ErrorMsg | None:
        if (path := self._sim_settings_path) is not None:
            try:
                sim_settings.save(path, **changes)
            except OSError as exc:
                log.error("simulation settings not saved: %s", exc)
                return self._err(cmd, ErrorCode.INTERNAL, f"could not write {path}: {exc}")
        return None

    def _keep_scene(self, cmd: Command) -> Result:
        draft = cmd.args["keep"]
        name = cmd.args["scene"]
        if (
            not self.device.is_sim
            or self._state not in (State.IDLE, State.DISCONNECTED)
            or not getattr(self.follower, "scene_trying", False)
            or cmd.args.get("undo") != self._scene_undo
            or self.follower.scene_revision != scenefile.revision(draft)
        ):
            return self._err(cmd, ErrorCode.BUSY, assisted.CHANGED)
        if failed := self._save_sim(cmd, scene=name):
            return failed
        self.follower.keep_scene(name)
        self._scene_previous = self._scene_undo = None
        self._assisted.withdraw()
        return self._ack(cmd)

    def _sim_scene(self, cmd: Command) -> Result:
        """Choose what is on the simulated table when the arm is next connected, and keep that."""
        if not hasattr(self.follower, "set_scene"):
            return self._err(cmd, ErrorCode.UNSUPPORTED, "Only a simulated arm has scenes.")
        name = cmd.args.get("scene")
        before = self.follower.scene_name
        draft = cmd.args.get("draft")
        undo = cmd.args.get("undo")
        if cmd.args.get("restore") and "assistant" in cmd.args:
            restore_file = cmd.args.get("restore_file")
            restore_trying = bool(cmd.args.get("restore_trying"))
            restore_saved = cmd.args.get("restore_saved")
            try:
                if isinstance(restore_file, scenefile.SceneFile):
                    self.follower.set_scene(name, restore_file, trying=restore_trying)
                else:
                    self.follower.set_scene(name)
            except ValueError as exc:
                return self._err(cmd, ErrorCode.RANGE, f"This scene cannot be used. {exc}")
            self._scene_previous = cmd.args.get("restore_previous")
            self._scene_undo = cmd.args.get("restore_undo")
            if self._warning == self._scene_warning:
                self._warning = None
            warning = None
            if isinstance(restore_saved, str):
                if failed := self._save_sim(cmd, scene=restore_saved):
                    saved = sim_settings.load(self._sim_settings_path)["scene"]
                    warning = (
                        f"Could not save the restored setting: {failed.message}. "
                        f"Next start will select {saved}."
                    )
            log.info("simulated scene restored: %s", name)
            return RestoredScene(id=cmd.id, cmd=cmd.type.value, warning=warning)
        if draft is not None and (
            "assistant" not in cmd.args or not isinstance(draft, scenefile.SceneFile)
        ):
            return self._err(cmd, ErrorCode.RANGE, "Only the assistant can try a checked draft.")
        if undo is not None and (undo != self._scene_undo or name != self._scene_previous):
            return self._err(cmd, ErrorCode.BUSY, assisted.CHANGED)
        was_trying = getattr(self.follower, "scene_trying", False)
        previous_file = getattr(self.follower, "scene_file", None)
        try:
            if draft is None:
                self.follower.set_scene(name)
            else:
                self.follower.set_scene(before, draft)
        except ValueError as exc:
            return self._err(cmd, ErrorCode.RANGE, f"This scene cannot be used. {exc}")
        if draft is None:
            if failed := self._save_sim(cmd, scene=name):
                if was_trying:
                    self.follower.set_scene(before, previous_file)
                else:
                    self._use_saved_scene(before)
                return failed
        if undo is not None or "assistant" not in cmd.args:
            self._scene_previous = self._scene_undo = None
        else:
            if not was_trying or self._scene_previous is None:
                self._scene_previous = before
            self._scene_undo = uuid.uuid4().hex
        if self._warning == self._scene_warning:
            self._warning = None
        log.info("simulated scene: %s", name)
        return self._ack(cmd)

    def _use_saved_scene(self, name: str) -> None:
        """A scene of the user may be gone or broken. The choice is kept: it can come back."""
        try:
            self.follower.set_scene(name)
        except ValueError as exc:
            log.warning("simulated scene %s not used: %s", name, exc)
            self.follower.set_scene(DEFAULT_SCENE)
            why = f'The scene "{name}" cannot be used, so the cube is on the table. {exc}'
            self._warning = self._scene_warning = why

    def _sim_reset(self, cmd: Command) -> Result:
        """Put the simulated cube in a new place; the arm and what it is doing stay."""
        if not hasattr(self.follower, "reset_scene"):
            return self._err(cmd, ErrorCode.UNSUPPORTED, "Only a simulated scene can be reset.")
        if self._state == State.RESETTING and self._phase != "ready":
            return self._err(cmd, ErrorCode.BUSY, "only between episodes")
        if "seed" in cmd.args:
            seed = cmd.args["seed"]
            if type(seed) is not int or not 0 <= seed <= MAX_SEED:
                return self._err(cmd, ErrorCode.RANGE, f"seed must be from 0 to {MAX_SEED}")
            self._reset_scene(seed)
        else:
            self._reset_scene()
        return self._ack(cmd)

    def _scene_id(self) -> str | None:
        if not self._hw_connected or not hasattr(self.follower, "scene_info"):
            return None
        return self.follower.scene_info()["scene_id"]

    def _placed_seed(self) -> int | None:
        """The seed that was asked for, once the objects are there and every picture shows it."""
        if self._scene_asked is None or not self.follower.scene_ready:
            return None
        return self._scene_asked

    def _reset_scene(self, seed: int | None = None) -> None:
        asked = self.follower.reset_scene() if seed is None else self.follower.reset_scene(seed)
        self._scene_asked = asked if self._state is State.IDLE else None
        log.info("simulated scene reset (seed %d)", asked)
        if self._rec is not None:
            self._rec.scene_new = True

    def _renew_scene(self, rec: RecSession) -> None:
        """Before each episode the simulated cube gets a new place, once: a place no episode has
        used yet is kept."""
        if rec.source == "sim" and not rec.scene_new:
            self._reset_scene()

    def _apply_preview(self) -> None:
        """Effective preview mode (``preview.during_recording`` can throttle it while recording;
        default "normal": the preview only peeks at frames, so it cannot starve recording)."""
        mode = self._preview
        if self._state in REC_STATES and mode != "off":
            mode = self.device.preview.during_recording
        self._preview_enc.set_mode(mode)  # type: ignore[arg-type]
        self._extra_previews.set_mode(mode)  # type: ignore[arg-type]
        self._effective_preview = mode

    def _recording_unavailable(self) -> str | None:
        if not self.device.is_sim or self._dataset_factory is not None:
            return None
        problem = lerobot_compat.problem(lerobot_compat.installed_version())
        return f"Recording needs LeRobot: {problem}" if problem else "recording is not configured"

    def _source(self) -> dict:
        """Where episodes recorded now come from, as the dataset keeps it."""
        if self.device.is_sim:
            return {"source": "sim", "sim": self.follower.scene_info()}
        return {"source": "mock" if self.device.is_mock else "real"}

    def _record_start(self, cmd: Command) -> Result:
        if reason := self._recording_unavailable():
            return self._err(cmd, ErrorCode.UNSUPPORTED, reason)
        # The snapshot shows the session only after it is open, and opening can take seconds
        # (LeRobot loads the dataset). Until then no job or delete may take this dataset.
        clean, error = validate_request(cmd.args)
        refused = self._record_start_refusal(cmd, clean, error)
        if refused is not None:
            return refused  # nothing was touched: teleop goes on
        assert clean is not None
        was_teleop = self._state is State.TELEOP
        if was_teleop:
            # Nobody watches the leader while the dataset opens, and a control gap in motion is an
            # emergency stop. The approach that follows starts from where the arm is held.
            try:
                self._do_stop()
            except RuntimeError as exc:
                return self._err(cmd, ErrorCode.INTERNAL, str(exc))
            self._publish(force=True)
        self._command_since = time.perf_counter()  # nothing moves: slow is not unresponsive
        result = self._open_recording(cmd, clean)
        if was_teleop and isinstance(result, ErrorMsg):
            message = f"{result.message.rstrip('.')}. Teleop was stopped."
            result = result.model_copy(update={"message": message})
        return result

    def _open_recording(self, cmd: Command, clean: dict) -> Result:
        self._opening = clean["dataset"]  # the name the others compare
        stack = contextlib.ExitStack()
        self._opening_guard = stack
        try:
            # Also held as a lock, so that a command-line delete cannot slip in either. It is
            # released after the status naming the dataset has been published (see _drain).
            free = stack.enter_context(self._dataset_guard(clean["dataset"]))
            result = self._record_start_now(cmd, clean, free)
        except BaseException:
            self._release_opening()
            raise
        if self._rec is None:  # it did not open: nothing will be published to wait for
            self._release_opening()
        return result

    def _release_opening(self) -> None:
        self._opening = None
        stack, self._opening_guard = self._opening_guard, None
        if stack is not None:
            stack.close()

    def _record_start_refusal(
        self, cmd: Command, clean: dict | None, error: str | None
    ) -> ErrorMsg | None:
        """What can be told at once, while the arm may still be following the leader."""
        if getattr(self.follower, "scene_trying", False):
            return self._err(cmd, ErrorCode.BUSY, "Keep the scene or put it back before recording.")
        if error:
            return self._err(cmd, ErrorCode.RANGE, error)
        assert clean is not None
        if self._rec is not None:  # previous session still saving/finalizing in the background
            return self._err(cmd, ErrorCode.BUSY, "the previous recording has not closed yet")
        if self._dataset_factory is None:
            return self._err(cmd, ErrorCode.UNSUPPORTED, "recording is not configured")
        if clean["only_successes"] and self._source()["source"] != "sim":
            return self._err(
                cmd,
                ErrorCode.UNSUPPORTED,
                "Only a simulated scene can tell whether an episode succeeded.",
            )
        if not self._camera_ok:
            return self._err(cmd, ErrorCode.RANGE, "camera not connected; recording needs a camera")
        full = self._disk_problem(clean["episode_s"])
        if full:
            return self._err(cmd, ErrorCode.RANGE, full)
        if not clean["append"] and self._recording_path(clean).exists():
            return self._err(cmd, ErrorCode.RANGE, f"dataset '{clean['dataset']}' already exists")
        if failed := getattr(self.follower, "scene_check_failed", None):
            return self._err(cmd, ErrorCode.RANGE, failed)
        return None

    def _recording_path(self, clean: dict) -> Path:
        return Path(self.device.datasets.write_root).expanduser() / clean["dataset"]

    def _record_start_now(self, cmd: Command, clean: dict, free: bool) -> Result:
        path = self._recording_path(clean)
        fps = self.device.loop.record_hz
        calib = {r: c.sha256 for r, c in self._calib.items()}
        source = self._source()
        append = clean["append"]
        if not free:
            return self._err(cmd, ErrorCode.BUSY, "a job or command is working on this dataset")
        if append:
            try:
                self._check_writable_dataset(clean["dataset"], cmd.args.get("dataset_id"))
            except (OSError, RuntimeError) as exc:
                return self._err(cmd, ErrorCode.RANGE, f"cannot continue: {exc}")
            problem = append_problem(
                path,
                int(fps),
                calib,
                {k: (c.height, c.width) for k, c in self.device.cameras.items()},
                **source,
            )
            if problem:
                return self._err(cmd, ErrorCode.RANGE, f"cannot continue: {problem}")
        elif path.exists():
            return self._err(cmd, ErrorCode.RANGE, f"dataset '{clean['dataset']}' already exists")
        versions = dict(self._versions)
        sidecar = new_sidecar(clean["task"], self.device.name, calib, versions, **source)
        base = 0
        old: dict | None = None
        if append:
            old = read_sidecar(path)
            base = episodes_in(path) or 0  # meta/info.json is what LeRobot itself continues from
            session = {k: sidecar[k] for k in ("task", "device", "created_at", "versions")}
            session["first_episode"] = base
            sidecar = {**old, "sessions": [*old.get("sessions", []), session]}
            sidecar.pop("validation", None)  # checked again when this session closes
        ds = None
        try:  # filesystem / dataset errors must not be mistaken for a lost bus
            path.parent.mkdir(parents=True, exist_ok=True)
            ds = self._dataset_factory(
                path, f"local/{clean['dataset']}", clean["task"], int(fps), append=append
            )
            write_sidecar(
                path, {**sidecar, "recording_status": "in_progress", "episodes_saved": base}
            )
        except Exception as exc:  # noqa: BLE001
            log.exception("could not %s dataset %s", "open" if append else "create", path)
            if ds is not None:
                with contextlib.suppress(Exception):
                    ds.close()
            if not append and not isinstance(exc, FileExistsError):
                remove_new_dataset(path)  # a folder that already existed is never ours to remove
            what = "open" if append else "create"
            return self._err(cmd, ErrorCode.INTERNAL, f"could not {what} dataset: {exc}")
        self._rec = RecSession(
            ds=ds,
            id=cmd.id,
            name=clean["dataset"],
            task=clean["task"],
            total=clean["episodes"],
            episode_s=clean["episode_s"],
            countdown_s=clean["countdown_s"],
            fps=fps,
            every=round(self.device.loop.teleop_hz / fps),  # exact: DeviceConfig checks it
            sidecar=sidecar,
            base=base,
            source=source["source"],
            only_successes=clean["only_successes"],
            review=clean["review"],
        )
        self._metrics["camera_wait_max_ms"] = None
        self._record_note = None
        self._dup_base = getattr(self.follower, "dup_frames", 0)
        # Ramp to the leader first (nothing recorded), then wait for the user in "ready".
        # The preparation above is not the motion: the control clock starts here.
        self._motion_from = self._last_tick = time.perf_counter()
        self._command_since = None
        try:
            self.follower.torque(True)
            self._torque = True
            self._start_approach()
        except Exception:
            # A bus error here is handled as a transient one (hold, stay IDLE); the session must
            # not stay open behind it, or no recording could be started again.
            self._rec = None
            with contextlib.suppress(Exception):
                ds.close()
            with contextlib.suppress(Exception):
                if append and old is not None:
                    write_sidecar(path, old)
                elif not append:
                    remove_new_dataset(path)
            self._set_idle_after_failed_start()
            raise
        log.info(
            "recording %s: %d x %.0f s, countdown %.0f s, user-paced",
            path,
            clean["episodes"],
            clean["episode_s"],
            clean["countdown_s"],
        )
        return self._ack(cmd)

    def _set_idle_after_failed_start(self) -> None:
        if self._state == State.RECORDING:  # _start_approach got as far as the state change
            self._set_state(State.IDLE)

    def _start_approach(self) -> None:
        """Ramp the follower to the leader (nothing recorded), then wait in "ready". Used at the
        start of a session and after the loop was blocked, when the leader may have moved."""
        start = self.follower.read_positions()
        lead = self.leader.read_positions()
        dur = move_duration(start, lead, self.safety.approach_speed, self.safety.approach_max_s)
        self._set_state(State.RECORDING)
        self._move = Move("approach", start, None, time.perf_counter(), dur, "ready")
        self._phase = "approach"

    def _record_step(self, now: float, lead: Positions) -> Positions | None:
        """One 60 Hz tick of RECORDING / RESETTING / SAVING. Returns follower positions if read."""
        rec = self._rec
        if rec is None:  # finalized while in a recording state (should not happen)
            self._set_state(State.IDLE)
            return None
        if self._state == State.RECORDING and self._phase == "approach":
            mv = self._move
            if mv is None or mv.done(now):
                self._move = None
                self._enter_ready(now)
            else:
                self._send(lerp(mv.start, lead, mv.alpha(now)))
            return None
        if self._state == State.RECORDING:
            rec.ticks += 1  # control every tick (60 Hz), a frame every `every`-th tick (30 Hz)
            if rec.ticks > 1:
                rec.late_max_ms = max(rec.late_max_ms, self._late_ms)
                rec.late_ticks += self._late_ms > self._period() * 1000
            positions = None
            if (rec.ticks - 1) % rec.every != 0:
                self._send(lead)
            else:
                # Observe first, then command (LeRobot's order): the action recorded with an
                # observation is the one decided while it was current.
                t0 = time.perf_counter()
                try:
                    if self._camera_job is not None:
                        raise TimeoutError("the camera is reconnecting")
                    obs = self.follower.observe()
                except TimeoutError as exc:
                    self._drop_episode_without_camera(rec, exc, now)
                    return None
                if self._trip_control_timeout(time.perf_counter()):
                    return None
                wait_ms = (time.perf_counter() - t0) * 1000
                rec.wait_max_ms = max(rec.wait_max_ms, wait_ms)
                worst = self._metrics.get("camera_wait_max_ms") or 0.0
                self._metrics["camera_wait_max_ms"] = round(max(worst, wait_ms), 1)
                if wait_ms > CAMERA_WAIT_LOG_MS:
                    log.warning("recording: observation took %.0f ms", wait_ms)
                action = self._send(lead)
                rec.ds.add_frame(obs, action)
                for joint, value in action.items():
                    rec.action_min[joint] = min(rec.action_min.get(joint, value), value)
                    rec.action_max[joint] = max(rec.action_max.get(joint, value), value)
                rec.frames += 1
                positions = {
                    k.removesuffix(".pos"): float(v) for k, v in obs.items() if k.endswith(".pos")
                }
            if now - rec.phase_t0 >= rec.episode_s:
                self._end_episode(now)
            return positions
        if self._state == State.RESETTING:  # ready / review (wait for the user) or countdown
            self._send(lead)
            if self._phase == "countdown" and (
                rec.scene_wait_t0 is not None or now - rec.phase_t0 >= rec.countdown_s
            ):
                self._begin_when_ready(now)
            return None
        # SAVING: keep following the leader while the episode is written in the background
        if rec.follow:
            self._send(lead)
        return None

    def _drop_episode_without_camera(self, rec: RecSession, exc: Exception, now: float) -> None:
        """The camera stopped during an episode: lose that episode only. The session stays open,
        the follower keeps following, and the next episode waits for a working camera."""
        log.error("recording: no camera frame (%s); episode %d discarded", exc, rec.index + 1)
        self._take_again(rec, now)
        name = getattr(exc, "camera", None)
        which = "Camera" if not name else "Cameras " + name if "," in name else f"Camera {name!r}"
        rec.camera_note = (
            f"{which} lost: episode {rec.index + 1} was discarded. Reconnect the camera, "
            "then record it again."
        )
        self._warning = rec.camera_note

    def _take_again(self, rec: RecSession, now: float) -> None:
        """Discard the take in progress, and wait for the user to record the episode again."""
        rec.held, rec.pending = False, None
        rec.ds.discard_episode()
        rec.frames = 0
        rec.attempt += 1
        rec.next_queued = False
        self._enter_ready(now)

    def _enter_ready(self, now: float, *, renew: bool = True) -> None:
        rec = self._rec
        assert rec is not None
        rec.scene_wait_t0 = None
        if renew:
            self._renew_scene(rec)
        rec.phase_t0 = now
        rec.frames = 0
        self._set_state(State.RESETTING)
        self._phase = "ready"
        log.info("ready for episode %d/%d (waiting for the user)", rec.index + 1, rec.total)

    def _start_countdown(self, now: float) -> None:
        rec = self._rec
        assert rec is not None
        rec.next_queued = False
        self._renew_scene(rec)  # a queued episode does not pass "ready"
        if not self._camera_fresh():  # e.g. a queued episode while the camera reconnects
            self._record_note = self._warning = CAMERA_LATE
            self._enter_ready(now)
            return
        full = self._disk_problem(rec.episode_s)
        if full:  # a queued episode: say why it did not start
            self._record_note = self._warning = full
            self._enter_ready(now)
            return
        rec.phase_t0 = now
        if rec.countdown_s <= 0:
            self._begin_when_ready(now)
            return
        self._set_state(State.RESETTING)
        self._phase = "countdown"

    def _begin_when_ready(self, now: float) -> None:
        """Begin the episode that is due. In simulation the cube's new place must be in the
        cameras' pictures first: the countdown stays up to ``SCENE_WAIT_S`` longer for it."""
        rec = self._rec
        assert rec is not None
        if rec.source != "sim" or self.follower.scene_ready:
            self._begin_episode(now)
        elif rec.scene_wait_t0 is None:
            rec.scene_wait_t0 = now
            if self._phase != "countdown":
                self._set_state(State.RESETTING)
                self._phase = "countdown"
        elif now - rec.scene_wait_t0 >= SCENE_WAIT_S:
            log.warning("recording: the simulated cube has no new place after %g s", SCENE_WAIT_S)
            thing, _ = self.follower.scene_objects
            self._record_note = self._warning = SCENE_BLOCKED.format(thing)
            rec.scene_new = False  # the next try asks for a place again
            self._enter_ready(now, renew=False)

    def _begin_episode(self, now: float) -> None:
        rec = self._rec
        assert rec is not None
        rec.frames = 0
        rec.ticks = 0
        rec.action_min.clear()
        rec.action_max.clear()
        rec.camera_note = None
        self._record_note = None
        rec.phase_t0 = now
        rec.dup_start = getattr(self.follower, "dup_frames", 0)
        rec.late_ticks, rec.late_max_ms, rec.wait_max_ms = 0, 0.0, 0.0
        if rec.source == "sim":
            rec.scene_new, rec.scene_wait_t0 = False, None
            rec.seed = self.follower.scene_seed
            rec.clock_start = self.follower.clock
        self._set_state(State.RECORDING)
        self._phase = "recording"
        if rec.review:
            self._collect_take()
        log.info("recording episode %d/%d", rec.index + 1, rec.total)

    def _end_episode(self, now: float) -> None:
        rec = self._rec
        assert rec is not None
        lost = self._lost_cameras()
        if lost:
            # Every way of finishing an episode ends here: a camera known to be gone means the
            # episode is incomplete, however it was finished (time, Next or Stop).
            names = ", ".join(lost)
            self._drop_episode_without_camera(
                rec, CameraFrameError(f"no frame from {names}", names), now
            )
            if rec.stop_requested:
                self._finalize_recording()
            return
        rec.pending = stats = self._episode_stats(rec, now)
        if rec.only_successes and stats.success is False:
            log.info("episode %d not kept: the cube was not in the bin", rec.index + 1)
            rec.pending = None
            rec.failed_takes += 1
            self._take_again(rec, now)
            names = self.follower.scene_objects
            self._record_note = self._warning = NOT_IN_BIN.format(*names)
            if rec.stop_requested:
                self._finalize_recording()
            return
        log.info(
            "episode %d done (%d frames, %d reused camera frames, %d late ticks)",
            rec.index + 1,
            stats.frames,
            stats.dup_frames,
            stats.late_ticks,
        )
        if rec.review and not rec.stop_requested:
            rec.held = True
            rec.phase_t0 = now
            self._set_state(State.RESETTING)
            self._phase = "review"
            return
        self._save_take(rec)

    def _save_take(self, rec: RecSession) -> None:
        """Write the finished take in the background. The arm can be stopped already."""
        rec.held = False
        self._take_preview = None
        if self._state in REC_STATES:
            self._set_state(State.SAVING)
            self._phase = "saving"
        self._start_background("save", lambda: self._save_episode(rec))

    def _episode_stats(self, rec: RecSession, now: float) -> EpisodeStats:
        from armlab.episodechecks import STILL

        wall = max(now - rec.phase_t0, 1e-6)
        dup = getattr(self.follower, "dup_frames", 0) - rec.dup_start
        on_time = rec.frames + 1 >= wall * rec.fps * (1 - TIMING_SLACK)
        speed = self._realtime_factor(rec)
        kept_up = speed is None or speed >= REALTIME_OK
        return EpisodeStats(
            index=rec.base + rec.index,
            frames=rec.frames,
            wall_s=round(wall, 2),
            dup_frames=dup,
            late_ticks=rec.late_ticks,
            max_tick_late_ms=round(rec.late_max_ms, 1),
            camera_wait_max_ms=round(rec.wait_max_ms, 1),
            realtime_factor=speed,
            timing_ok=on_time and kept_up and dup <= max(1, rec.frames * DUP_FRAMES_OK),
            still_joints=[
                f"{joint}.pos"
                for joint, low in rec.action_min.items()
                if rec.action_max[joint] - low <= STILL
            ],
            success=self._cube_in_bin(rec),
        )

    def _cube_in_bin(self, rec: RecSession) -> bool | None:
        return self.follower.scene_success if rec.source == "sim" else None

    def _realtime_factor(self, rec: RecSession) -> float | None:
        """Simulated time per elapsed time in this episode; None on a real arm."""
        start, end = rec.clock_start, getattr(self.follower, "clock", None)
        if start is None or end is None or end[1] <= start[1]:
            return None
        return round((end[0] - start[0]) / (end[1] - start[1]), 3)

    def _disk_problem(self, episode_s: float) -> str | None:
        cameras = [(c.width, c.height) for c in self.device.cameras.values()]
        folder = Path(self.device.datasets.write_root).expanduser()
        need = episode_bytes(cameras, self.device.loop.record_hz, episode_s)
        return disk_shortfall(folder, need)

    def _write_recording_status(self, rec: RecSession, status: str, saved: int) -> None:
        try:
            write_sidecar(
                rec.ds.path,
                {**rec.sidecar, "recording_status": status, "episodes_saved": rec.base + saved},
            )
        except OSError as exc:
            rec.sidecar_error = exc
            log.error("could not update the dataset sidecar: %s", exc)

    def _save_episode(self, rec: RecSession) -> None:
        rec.ds.save_episode()
        if rec.pending is not None:
            row = {**rec.pending.model_dump(exclude={"success"}), "source": rec.source}
            if rec.source == "sim":
                row["sim"] = {
                    "seed": rec.seed,
                    "attempt": rec.attempt,
                    "success": rec.pending.success,
                }
            rec.sidecar.setdefault("episodes", []).append(row)
        self._write_recording_status(rec, "in_progress", rec.saved + 1)

    def _streaming_failure(self, error: StreamingEncodeError, operation: str) -> None:
        """Hold and latch before cancelling video work; keep any earlier safety latch."""
        rec = self._rec
        assert rec is not None
        recording = self._state == State.RECORDING
        message = (
            f"Could not {operation} {'dataset' if operation == 'close' else 'episode'}: {error}"
        )
        if operation == "record":
            message += ". Episode discarded."

        try:
            if self._latched() and self._failure_hint is not None:
                self._record_note = self._warning = message
            else:
                if (
                    self._hw_connected
                    and not self._latched()
                    and rec.follow
                    and not self._hold_follower("streaming encoder failure")
                ):
                    self._latch_estop()
                    message += f". {HOLD_FAILED}"
                self._to_error(FailureHint.SAVE_FAILED, message)
        except Exception:  # noqa: BLE001 - the state is latched before preview changes
            log.exception("could not report streaming encoder failure")
        finally:
            if operation != "close":
                # The first camera can already be queued even when add_frame failed
                # before incrementing rec.frames. Discard that partial take as well.
                self._abort_recording_safely(
                    "streaming encoder failure", recording, discard_empty=recording
                )

    @staticmethod
    def _adopt_repair_record(rec: RecSession) -> None:
        """The repair rewrote the sidecar (repair record, filtered episodes): keep that."""
        disk = read_sidecar(rec.ds.path)
        for key in ("episodes", "repair", "validation"):
            if key in disk:
                rec.sidecar[key] = disk[key]
            else:
                rec.sidecar.pop(key, None)

    def _close_dataset(self, rec: RecSession) -> None:
        error: BaseException | None = None
        try:
            rec.ds.close()
        except BaseException as exc:  # noqa: BLE001 - re-raised after the repair
            error = exc
        status = "complete"
        if error is not None or rec.save_failed:
            status = "incomplete"
            try:
                kept = rec.ds.recover()
            except Exception:  # noqa: BLE001
                log.exception("could not repair %s", rec.ds.path)
            else:
                if kept is not None:
                    status, rec.saved, rec.recovered = "repaired", kept - rec.base, True
                    self._adopt_repair_record(rec)
        if status == "complete" and rec.base + rec.saved == 0:
            # a new dataset without episodes would only be listed as a "complete" empty one
            shutil.rmtree(rec.ds.path, ignore_errors=True)
            return
        self._write_recording_status(rec, status, rec.saved)
        if error is not None:
            raise error
        if status != "incomplete" and rec.base + rec.saved:
            try:
                rec.problems = rec.ds.validate()
            except Exception:  # noqa: BLE001 - the dataset is closed; only the check failed
                log.exception("could not check %s", rec.ds.path)

    def _account_save(self, rec: RecSession, error: BaseException | None) -> None:
        if error is None:
            rec.saved += 1
        else:
            rec.save_failed = True

    def _start_background(self, kind: str, fn) -> None:
        rec = self._rec
        assert rec is not None and rec.bg is None

        def run() -> None:
            oscompat.lower_current_thread_priority()  # encoding yields the CPU to the loop
            try:
                fn()
            except BaseException as exc:  # noqa: BLE001 - reported back to the worker
                rec.bg_error = exc

        rec.bg_kind, rec.bg_error, rec.bg_t0 = kind, None, time.perf_counter()
        rec.sidecar_error = None
        if kind == "finalize":
            rec.finalizing = True
            if self._state == State.SAVING:
                self._phase = "finalizing"
        # Not a daemon: interpreter exit must not kill a half-written dataset.
        rec.bg = threading.Thread(target=run, name=f"armlab-{kind}", daemon=False)
        rec.bg.start()

    def _poll_background(self, now: float) -> None:
        rec = self._rec
        if rec is None or rec.bg is None or rec.bg.is_alive():
            return
        kind, error = rec.bg_kind, rec.bg_error
        took = now - rec.bg_t0
        rec.bg = rec.bg_kind = None
        sidecar_warning = (
            f"Could not write dataset sidecar file: {rec.sidecar_error}"
            if rec.sidecar_error is not None
            else None
        )
        if sidecar_warning:
            self._warning = sidecar_warning
        if kind == "save":
            self._account_save(rec, error)
            if error is not None:
                log.error("saving episode %d failed: %r", rec.index + 1, error)
                if isinstance(error, StreamingEncodeError):
                    self._streaming_failure(error, "save")
                else:
                    self._finalize_recording()
                    self._to_error(FailureHint.SAVE_FAILED, f"Could not save episode: {error}")
                return
            log.info("episode %d saved in %.1f s", rec.index + 1, took)
            if rec.kept_by_stop and rec.pending is not None:
                self._record_note = self._warning = TAKE_KEPT.format(rec.pending.index + 1)
            rec.last = rec.pending
            rec.index += 1
            rec.attempt = 0
            done = rec.saved >= rec.total or rec.stop_requested
            if self._state != State.SAVING or done or not rec.follow:
                self._finalize_recording()
            elif rec.next_queued:
                self._start_countdown(now)
            else:
                self._enter_ready(now)
            return
        # finalize finished
        log.info("dataset %s closed (%d episodes, %.1f s)", rec.ds.path, rec.saved, took)
        if isinstance(error, StreamingEncodeError):
            self._streaming_failure(error, "close")
        self._rec = None
        if error is not None:
            log.error("finalizing %s failed: %r", rec.ds.path, error)
        if rec.problems:
            log.error("dataset %s failed its check: %s", rec.ds.path, "; ".join(rec.problems))
            note = f"Dataset '{rec.name}' has problems: {rec.problems[0]}"
            self._record_note = self._warning = note
        if rec.recovered:  # shown with the error that caused it, which is already on screen
            note = f"{rec.base + rec.saved} episode(s) kept in dataset '{rec.name}'."
            if self._error_msg:
                self._error_msg = f"{self._error_msg} {note}"
            else:
                self._record_note = self._warning = note
        if self._state == State.SAVING:
            self._set_state(State.IDLE)
            if error is not None:
                self._to_error(FailureHint.SAVE_FAILED, f"Could not close dataset: {error}")
        elif error is not None:  # e.g. closed after an estop: still tell the user
            self._warning = f"Could not close dataset: {error}"

    def _finalize_recording(self) -> None:
        rec = self._rec
        if rec is None or rec.finalizing:
            return
        if rec.held:  # complete: only the person may discard it. _poll_background closes after it
            rec.stop_requested = True
            self._save_take(rec)
            return
        if self._phase == "approach":
            # The approach ramp is unfinished: never jump to the raw leader pose while closing.
            rec.follow = False
            self._move = None
            if self._hw_connected:
                self.follower.hold()
        if rec.frames and rec.bg is None and self._state == State.RECORDING:
            rec.ds.discard_episode()
            rec.frames = 0
        if self._state in REC_STATES and self._state != State.SAVING:
            self._set_state(State.SAVING)
        if rec.bg is None:
            self._start_background("finalize", lambda: self._close_dataset(rec))

    def _abort_recording(
        self,
        why: str,
        *,
        change_state: bool = True,
        recording: bool | None = None,
        discard_empty: bool = False,
    ) -> None:
        """Stop/estop/fault: drop the episode in progress (never save half an episode), but save
        a finished take that still waits for a decision.
        ``recording`` says whether one was in progress when the state was already latched."""
        rec = self._rec
        if recording is None:
            recording = self._state == State.RECORDING
        if rec is None:
            return
        log.warning("recording aborted (%s)", why)
        rec.follow = False
        rec.stop_requested = True
        rec.next_queued = False
        rec.kept_by_stop = rec.kept_by_stop or rec.held  # a second press finds it saving
        if rec.bg is not None:
            return  # the running save/finalize finishes; _poll_background then finalizes
        if recording and (rec.frames or discard_empty):
            try:
                rec.ds.discard_episode()
            except Exception:  # noqa: BLE001 - the dataset is closed and repaired below
                log.exception("discarding the episode failed")
                rec.save_failed = True
            rec.frames = 0
        if change_state or rec.held:
            self._finalize_recording()
        else:
            self._start_background("finalize", lambda: self._close_dataset(rec))

    def _wait_at_exit(self, rec: RecSession, end: float) -> bool:
        """Wait until ``end`` for the background work of a recording, and answer stop and E-STOP
        meanwhile. True if there was one."""
        stopped = False
        while rec.bg is not None and rec.bg.is_alive() and time.perf_counter() < end:
            stopped = self._process_fast() or stopped
            self._last_tick = time.perf_counter()
            self._publish()
            rec.bg.join(0.02)
        return stopped

    def _close_recording_now(self) -> bool:
        """Shutdown path: finish whatever runs, drop the partial episode, close the dataset.
        True if a stop or an emergency stop came meanwhile."""
        rec = self._rec
        if rec is None:
            return False
        end = time.perf_counter() + BG_SHUTDOWN_TIMEOUT_S
        stopped = False
        if rec.held:
            self._save_take(rec)
        if rec.bg is not None:
            stopped = self._wait_at_exit(rec, end)
            if rec.bg.is_alive():  # never close a dataset that is still being written
                log.error("background %s still running at shutdown; dataset left open", rec.bg_kind)
                return stopped
            if rec.bg_kind == "save":
                self._account_save(rec, rec.bg_error)
            if rec.bg_error is not None:
                log.error("background %s failed before shutdown: %r", rec.bg_kind, rec.bg_error)
        if not rec.finalizing or rec.bg_kind == "save":
            try:
                if rec.frames and self._state == State.RECORDING:
                    rec.ds.discard_episode()
                rec.bg = None
                self._start_background("finalize", lambda: self._close_dataset(rec))
                stopped = self._wait_at_exit(rec, end) or stopped
                if rec.bg.is_alive():
                    log.error("closing the dataset did not finish at shutdown")
                    return stopped
                if rec.bg_error is not None:
                    raise rec.bg_error
            except Exception:  # noqa: BLE001
                log.exception("closing the dataset on shutdown failed")
        self._rec = None
        return stopped

    def _record_next(self, cmd: Command) -> Result:
        rec = self._rec
        if rec is None:
            return self._err(cmd, ErrorCode.BUSY, "no recording")
        now = time.perf_counter()
        phase = self._phase
        if phase in ("ready", "countdown") and not self._camera_fresh():
            primary_key = next(iter(self.device.cameras), None)
            silent = [k for k in self._lost_cameras() if k != primary_key]
            reason = (
                _extra_camera_msg(silent)
                if silent
                else "camera not delivering frames: reconnect the camera"
            )
            return self._err(cmd, ErrorCode.BUSY, reason)
        if phase == "ready":
            full = self._disk_problem(rec.episode_s)
            if full:
                return self._err(cmd, ErrorCode.RANGE, full)
            self._start_countdown(now)
        elif phase == "countdown":
            self._begin_when_ready(now)
        elif phase == "recording":
            if rec.frames < rec.fps:  # same 1 s minimum as record_stop
                return self._err(cmd, ErrorCode.BUSY, "episode must be at least 1 s")
            self._end_episode(now)
        elif phase == "review":
            self._save_take(rec)
        elif phase == "saving" and not rec.stop_requested:
            rec.next_queued = True
        elif phase == "approach":
            return self._err(cmd, ErrorCode.BUSY, "follower is still approaching the leader")
        return self._ack(cmd)

    def _record_rerecord(self, cmd: Command) -> Result:
        rec = self._rec
        if rec is None or self._phase not in ("recording", "review"):
            return self._err(cmd, ErrorCode.BUSY, "only while an episode is being recorded")
        log.info("episode %d discarded for re-recording", rec.index + 1)
        rec.redone += 1
        self._take_again(rec, time.perf_counter())
        return self._ack(cmd)

    def _record_stop(self, cmd: Command) -> Result:
        rec = self._rec
        if rec is None:
            return self._err(cmd, ErrorCode.BUSY, "no recording")
        keep = cmd.args.get("keep", True)
        if not isinstance(keep, bool):
            return self._err(cmd, ErrorCode.RANGE, "keep must be true or false")
        rec.stop_requested = True
        rec.next_queued = False
        if rec.held and not keep:
            rec.held, rec.pending = False, None
            rec.ds.discard_episode()
            rec.frames = 0
        long_enough = self._phase == "recording" and rec.frames >= rec.fps
        if self._state == State.RECORDING and long_enough and keep:
            self._end_episode(time.perf_counter())  # keep it (>= 1 s); finalize after the save
        elif self._state != State.SAVING:
            self._finalize_recording()
        return self._ack(cmd)

    def _check_client_gone(self, now: float) -> None:
        """Act on "last web client gone" only after CLIENT_GONE_GRACE_S without a reconnect."""
        if (why := self._assisted.must_end(self._clients)) is not None:
            moving = self._policy or self._replay
            if moving is None:
                self._do_stop()
            else:
                moving.fail(why)  # the step of this tick stops the arm
        if self._client_gone_at is None:
            return
        run = self._policy or self._replay
        if run is not None:
            # No grace: the arm moves by itself, and whoever could stop it has just left.
            self._client_gone_at = None
            run.fail("The panel that had control was closed or lost its connection.")
            return  # the step of this tick stops the arm
        if self._clients > 0:
            rec = self._rec
            if rec is not None and not rec.stop_requested:
                log.info("web client back; recording continues")
            else:
                log.info("web client back")
            self._client_gone_at = None
            return
        if now - self._client_gone_at < CLIENT_GONE_GRACE_S:
            return
        self._client_gone_at = None
        rec = self._rec
        if rec is None or rec.stop_requested:
            return
        log.warning("no web client for %.0f s: stopping the recording", CLIENT_GONE_GRACE_S)
        rec.stop_requested = True
        rec.next_queued = False
        # Nobody is watching: an episode still being recorded is discarded, not saved. A save
        # already running finishes, then the dataset is finalized.
        if self._state != State.SAVING:
            self._finalize_recording()

    # ------------------------------------------------------------------ snapshot

    def _hz(self) -> float | None:
        if len(self._tick_stamps) < 10:
            return None
        span = self._tick_stamps[-1] - self._tick_stamps[0]
        return round((len(self._tick_stamps) - 1) / span, 1) if span > 0 else None

    def _refresh_port_list(self) -> None:  # runs on a helper thread: it only lists, never opens
        try:
            self._port_list = serialports.list_ports()
        except Exception as exc:  # noqa: BLE001
            log.warning("listing the serial ports failed: %s", exc)

    def _cached_port_list(self) -> list[serialports.SerialPort] | None:
        """The last OS port list (None before the first one is ready). The listing itself runs off
        the worker thread: on Windows it can take long enough to stall the 60 Hz loop."""
        now = time.perf_counter()
        job = self._port_list_job
        if (job is None or not job.is_alive()) and now - self._port_list_at >= PORT_LIST_S:
            self._port_list_at = now
            self._port_list_job = threading.Thread(
                target=self._refresh_port_list, name="armlab-ports", daemon=True
            )
            self._port_list_job.start()
        return self._port_list

    def _port_status(self) -> dict[str, bool]:
        """Is each arm's USB adapter plugged in? Never opens the bus (serialports.present).
        Never raises: a failure here must not turn into a worker error."""
        now = time.perf_counter()
        if now - self._ports_at < PORT_CHECK_S:
            return dict(self._ports)
        self._ports_at = now
        try:
            # Of the device, not of `_arms`: the panel offers a missing leader once it is there.
            named = {"follower": self.device.robot.port, "leader": self.device.teleop.port}
            # /dev paths are checked on the filesystem; COM ports need the port list for both arms
            on_fs = all(p.startswith("/dev/") or serialports.is_mock(p) for p in named.values())
            listed = None if on_fs else self._cached_port_list()
            if not on_fs and listed is None:
                return dict(self._ports)  # first listing not ready yet
            self._ports = {role: serialports.present(port, listed) for role, port in named.items()}
        except Exception as exc:  # noqa: BLE001
            log.warning("checking the USB adapters failed: %s", exc)
        return dict(self._ports)

    def _refresh_disk(self, folder: Path, gen: int) -> None:  # runs on a helper thread
        try:
            free = free_bytes(folder)
            gb = None if free is None else round(free / 1e9, 1)
        except Exception as exc:  # noqa: BLE001
            log.warning("checking free disk space failed: %s", exc)
            return
        with self._lock:
            if gen == self._disk_gen:
                self._disk_gb = gb

    def _host_status(self) -> HostStatus:
        agent, total, cores = self._cpu.read()
        now = time.perf_counter()
        folder = Path(self.device.datasets.write_root).expanduser()
        self._disk_threads = [t for t in self._disk_threads if t.is_alive()]
        folder_changed = folder != self._disk_folder
        same_folder_busy = not folder_changed and any(
            getattr(t, "_disk_folder", None) == folder for t in self._disk_threads
        )
        due = folder_changed or (not same_folder_busy and now - self._disk_at >= DISK_CHECK_S)
        if due and len(self._disk_threads) < DISK_MAX_THREADS:
            with self._lock:
                if folder_changed:
                    self._disk_gen += 1
                    self._disk_gb = None
                gen = self._disk_gen
            self._disk_at = now
            self._disk_folder = folder
            thread = threading.Thread(
                target=self._refresh_disk,
                args=(folder, gen),
                name="armlab-disk",
                daemon=True,
            )
            thread._disk_folder = folder  # type: ignore[attr-defined]
            self._disk_threads.append(thread)
            thread.start()
        with self._lock:
            disk_gb = self._disk_gb
        return HostStatus(
            cpu_agent_pct=agent,
            cpu_total_pct=total,
            cpu_cores=cores,
            temp_c=self._host_temp.read(),
            disk_free_gb=disk_gb,
        )

    def _cameras_status(self) -> dict[str, CameraKeyStatus]:
        """Every configured camera by name, from the timestamps the capture threads publish."""
        ages = getattr(self.follower, "camera_ages", None)
        if ages is None or not self._hw_connected or self.camera is None:
            return {}
        try:
            seen = ages()
        except Exception:  # noqa: BLE001 - unknown is shown as "no frames", never as fine
            seen = {}
        primary = next(iter(self.device.cameras), None)
        out = {}
        sim = self.device.is_sim
        # the configured cameras, whatever the backend returns
        for key, configured in self.device.cameras.items():
            age = seen.get(key)
            out[key] = CameraKeyStatus(
                primary=key == primary,
                age_ms=None if age is None else round(age * 1000, 1),
                problem="no frames" if age is None or age > CAMERA_SILENT_S else None,
                ready=age is not None and age <= OBS_MAX_FRAME_AGE_MS / 1000,
                preview_fps=(None if key == primary and not sim else self._extra_previews.fps(key)),
                source=configured.path if sim else None,
                size=(configured.width, configured.height) if sim else None,
            )
        return out

    def _camera_status(self) -> CameraStatus:
        problem = self._primary_camera_trouble()
        timestamp = self.camera.latest_timestamp() if self._camera_ok and self.camera else None
        now = time.perf_counter()
        age = None if timestamp is None else round(max(0.0, now - timestamp) * 1000, 1)
        selected = self._selected_preview_camera()
        if selected is None:
            return CameraStatus(
                problem=problem,
                age_ms=age,
                preview=self._effective_preview,
                preview_view=self._preview_view,
                preview_angle=self._preview_angle,
                preview_stale=True,
                preview_watched=False,
                preview_fps=self._preview_enc.normal_fps,
                preview_width=self._preview_enc.width,
            )
        capture_age = age
        if self._preview_view == "table":
            try:
                ts = selected.latest_timestamp()
            except Exception:  # noqa: BLE001 - a failed optional preview is only stale
                ts = None
            capture_age = None if ts is None else round(max(0.0, now - ts) * 1000, 1)
        fps, preview_age, preview_stale, watched = self._preview_enc.status_stats()
        return CameraStatus(
            problem=problem,
            fps=fps,
            age_ms=age,
            preview_capture_age_ms=capture_age,
            preview_age_ms=preview_age,
            preview_watched=watched,
            # The encoder only makes JPEGs with a viewer; the selected capture's age determines
            # whether a fresh stream can start, independently of the recording camera.
            preview_stale=(preview_stale and watched)
            or capture_age is None
            or capture_age > MAX_FRAME_AGE_MS,
            preview=self._effective_preview,
            preview_view=self._preview_view,
            preview_angle=self._preview_angle,
            preview_fps=self._preview_enc.normal_fps,
            preview_width=self._preview_enc.width,
        )

    def _record_phase_token(self) -> str | None:
        rec = self._rec
        if rec is None:
            return None
        return f"{rec.id}:{rec.index}:{self._phase}:{rec.phase_t0}"

    def _job_status(self, now: float) -> JobStatus:
        rec, run = self._rec, self._policy
        if self._replay is not None:
            return JobStatus(
                phase=self._phase,
                elapsed_s=round(self._replay.elapsed(now), 3),
                duration_s=self._replay.recorded.seconds,
                timer_running=self._replay.began is not None,
            )
        if run is not None:
            return JobStatus(
                phase=self._phase,
                elapsed_s=round(run.elapsed(now), 3),
                duration_s=run.seconds,
                timer_running=run.began is not None,
            )
        if rec is None:
            return JobStatus(phase=self._phase)
        phase = self._phase
        duration = {"recording": rec.episode_s, "countdown": rec.countdown_s}.get(phase or "")
        saving = rec.bg is not None
        if saving:
            elapsed = now - rec.bg_t0
        elif rec.phase_t0:
            elapsed = now - rec.phase_t0
        else:
            elapsed = None
        return JobStatus(
            dataset=rec.name,
            task=rec.task,
            episode=rec.index,
            episodes_total=rec.total,
            episodes_saved=rec.saved,
            frame=rec.frames,
            elapsed_s=None if elapsed is None else round(elapsed, 3),
            duration_s=duration,
            timer_running=phase in ("countdown", "recording") or saving,
            phase=phase,
            phase_token=self._record_phase_token(),
            min_frames_to_save=math.ceil(rec.fps),
            save_elapsed_s=round(now - rec.bg_t0, 2) if saving else None,
            next_queued=rec.next_queued,
            countdown_s=rec.countdown_s,
            stop_requested=rec.stop_requested,
            last_episode=rec.last,
            take=rec.pending if rec.held else None,
            redone=rec.redone,
            cube_in_bin=self._cube_in_bin(rec),
            failed_takes=rec.failed_takes if rec.only_successes else None,
        )

    def _rest_status(self) -> RestStatus:
        if self._rest is None:
            return RestStatus()
        return RestStatus(
            available=True,
            valid=self._rest_valid(),
            saved_at=self._rest.saved_at,
            positions=dict(self._rest.positions),
        )

    def _tick_percentiles(self, now: float) -> dict[str, float]:
        """p99 of the tick time and of the tick spacing error. Sorting hundreds of values at every
        publish was the dearest part of a tick; they only need to be fresh once a second."""
        if now - self._percentiles_at < PERCENTILES_EVERY_S and self._percentiles:
            return self._percentiles
        out: dict[str, float] = {}
        if self._tick_ms:
            ordered = sorted(self._tick_ms)
            out["tick_p99_ms"] = round(ordered[int(0.99 * (len(ordered) - 1))], 2)
        if len(self._tick_stamps) >= 20:
            stamps = list(self._tick_stamps)
            period = self._period()
            dev = sorted(
                abs((b - a) - period) * 1000 for a, b in zip(stamps, stamps[1:], strict=False)
            )
            out["tick_jitter_p99_ms"] = round(dev[int(0.99 * (len(dev) - 1))], 2)
        self._percentiles, self._percentiles_at = out, now
        return out

    def _publish(self, force: bool = False) -> None:
        now = time.perf_counter()
        if not force and now - self._last_publish < PUBLISH_MIN_INTERVAL_S:
            return
        self._last_publish = now
        self._seq += 1
        metrics = dict(self._metrics)
        if self._rec is not None:
            metrics["camera_dup_frames"] = float(
                getattr(self.follower, "dup_frames", 0) - self._dup_base
            )
        metrics.update(self._tick_percentiles(now))
        snap = StatusSnapshot(
            seq=self._seq,
            state=self._state,
            sim=self.device.is_sim,
            mock=self.device.is_mock,
            stops=self._stops,
            sim_gripper_turn=getattr(self.follower, "gripper_turn", None),
            sim_scene=getattr(self.follower, "scene_name", None),
            sim_scene_revision=getattr(self.follower, "scene_revision", None),
            sim_scene_trying=getattr(self.follower, "scene_trying", False),
            sim_scene_previous=self._scene_previous,
            sim_scene_undo=self._scene_undo,
            sim_success=getattr(self.follower, "scene_success", None),
            sim_scene_id=self._scene_id(),
            sim_seed=self._placed_seed(),
            hz=self._hz(),
            failure_hint=self._failure_hint,
            message=self._error_msg or self._warning,
            joints={k: dict(v) for k, v in self._joints.items()},
            leader_missing=self._hw_connected and self._leader_missing,
            movable={j: list(reach) for j, reach in self._limits.items()}
            if self._hw_connected and self._movable()
            else {},
            temp_c={k: dict(v) for k, v in self._temp.items()},
            voltage_v=dict(self._voltage),
            health_samples={
                role: HealthSampleStatus(
                    suspect_joints=self._health_filter.suspicious_joints.get(role, []),
                    live=self._hw_connected,
                )
                for role in self._health_at
            },
            calibration=dict(self._calib),
            job=self._job_status(now),
            rest=self._rest_status(),
            policy=self._model_status(now),
            replay=self._replay_status(),
            assistant=self._assisted.status(),
            torque=self._torque,
            camera=self._camera_status(),
            cameras=self._cameras_status(),
            host=self._host_status(),
            ports=self._port_status(),
            clients=self._clients,
            versions=self._versions,
            metrics=metrics,
        )
        with self._lock:
            self._snap = snap
            self._snap_health_at = dict(self._health_at)

    def benchmark_samples(self, after: int = 0) -> dict:
        """Read-only snapshot of buffered control-loop tick samples after ``after``."""
        samples, next_seq, dropped = self._bench_ring.read(after)
        current_mb, peak_mb = rss_mb()
        return {
            "next_seq": next_seq,
            "dropped": dropped,
            "rss_current_mb": current_mb,
            "rss_peak_mb": peak_mb,
            "samples": [
                {
                    "seq": s.seq,
                    "t_s": round(s.t_s, 6),
                    "dt_ms": None if s.dt_ms is None else round(s.dt_ms, 3),
                    "tick_ms": round(s.tick_ms, 3),
                    "period_ms": round(s.period_ms, 3),
                    "state": s.state,
                    "phase": s.phase,
                }
                for s in samples
            ],
        }
