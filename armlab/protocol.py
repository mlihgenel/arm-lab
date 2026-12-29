"""Wire protocol: commands, replies and the status snapshot (schema v1).

Single source of truth for message shapes (docs/protocol.md). Field names are kept
transport-neutral, so a bridge to another transport (for example ZMQ) can reuse them.
"""

from __future__ import annotations

import time
import uuid
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field

SCHEMA_VERSION = 1
WS_PING_PREFIX = "ping:"
WS_PONG_PREFIX = "pong:"
WS_NONCE_MAX_DIGITS = 12
WS_RTT_INTERVAL_S = 1.0


class State(str, Enum):
    DISCONNECTED = "DISCONNECTED"
    CONNECTING = "CONNECTING"
    IDLE = "IDLE"
    TELEOP = "TELEOP"
    RECORDING = "RECORDING"
    RESETTING = "RESETTING"
    SAVING = "SAVING"
    REPLAY = "REPLAY"
    PARKING = "PARKING"
    POLICY = "POLICY"  # a trained model drives the follower
    ERROR = "ERROR"
    ESTOP = "ESTOP"


class CommandType(str, Enum):
    CONNECT = "connect"
    DISCONNECT = "disconnect"
    TELEOP_START = "teleop_start"
    STOP = "stop"
    ESTOP = "estop"
    ESTOP_RESET = "estop_reset"
    REST_SAVE = "rest_save"
    REST_GO = "rest_go"
    PARK = "park"
    CALIB_WRITE = "calib_write"
    RECORD_START = "record_start"
    RECORD_NEXT = "record_next"
    RECORD_RERECORD = "record_rerecord"
    RECORD_STOP = "record_stop"
    REPLAY_HOME = "replay_home"
    REPLAY_START = "replay_start"
    POLICY_HOME = "policy_home"
    POLICY_START = "policy_start"
    PREVIEW_SET = "preview_set"
    SIM_GRIPPER = "sim_gripper"  # {"turn": 0|90|180|270}: only the simulated arm
    SIM_SCENE = "sim_scene"  # {"scene": <name>}: only the simulated arm, disconnected
    SIM_RESET = "sim_reset"  # a new place for the cube: only the simulated arm
    SIM_JOINTS = "sim_joints"  # {"joints": {name: value}}: only the simulated arm goes there
    SIM_LEADER = "sim_leader"  # the simulated arm gets the leader that was missing at `connect`
    SIM_PLAY = "sim_play"  # a movement that the agent worked out: not for clients
    ASSISTANT_ALLOW = "assistant_allow"  # {"on": bool}: AI apps may move the simulated arm
    CAMERA_RECONNECT = "camera_reconnect"


class ErrorCode(str, Enum):
    SCHEMA = "schema"  # malformed body
    RANGE = "range"  # value out of range
    BUSY = "busy"  # not allowed in the current state
    VERSION = "version"  # unknown schema version
    INTERNAL = "internal"
    CANCELLED = "cancelled"
    STALE_PHASE = "stale_phase"
    UNSUPPORTED = "unsupported"  # recognised but not implemented yet


class FailureHint(str, Enum):
    ARM_MISSING = "arm_missing"  # the message says which arm is not plugged in
    LINK_LOST = "link_lost"
    SIM_LOST = "sim_lost"
    OVERTEMP = "overtemp"
    UNDERVOLT = "undervolt"
    CALIB_MISMATCH = "calib_mismatch"
    PORT_SWAP = "port_swap"
    SAVE_FAILED = "save_failed"


def _new_id() -> str:
    return uuid.uuid4().hex


class Command(BaseModel):
    type: CommandType
    v: int = SCHEMA_VERSION
    id: str = Field(default_factory=_new_id)
    args: dict[str, Any] = Field(default_factory=dict)


class Ack(BaseModel):
    type: Literal["ack"] = "ack"
    v: int = SCHEMA_VERSION
    id: str
    cmd: str
    t: float = Field(default_factory=time.time)


class ReleasedForUndo(Ack):
    """Internal reply: the simulated arm had its leader when it was released for undo."""

    leader_connected: bool


class RestoredScene(Ack):
    """Internal reply: the previous scene is in memory, but its setting may not be saved."""

    warning: str | None = None


class ErrorMsg(BaseModel):
    type: Literal["error"] = "error"
    v: int = SCHEMA_VERSION
    id: str
    cmd: str
    code: ErrorCode
    message: str = ""


class PendingCommand(BaseModel):
    type: Literal["pending"] = "pending"
    v: int = SCHEMA_VERSION
    id: str
    cmd: str


class CalibrationStatus(BaseModel):
    id: str | None = None
    match: bool | None = None
    sha256: str | None = None
    # joint -> {field: [file_value, motor_value]} for fields that differ (empty when matching)
    diff: dict[str, dict[str, list[int]]] = Field(default_factory=dict)


class EpisodeStats(BaseModel):
    """How well one episode was recorded (also kept per episode in the dataset's sidecar)."""

    index: int
    frames: int
    wall_s: float
    dup_frames: int  # observations that reused the previous camera frame
    late_ticks: int  # control ticks more than one period late
    max_tick_late_ms: float
    camera_wait_max_ms: float
    realtime_factor: float | None = None  # simulated time / elapsed time; None on a real arm
    # frames match the elapsed time, few camera frames were reused, the simulation kept up
    timing_ok: bool
    still_joints: list[str] = Field(default_factory=list)
    success: bool | None = None  # the simulated cube was in the bin at the end; None: not known


class JobStatus(BaseModel):
    """Current job. ``phase``:
    teleop: "approach" | "follow"; rest/park: "parking"; `sim_joints`: "by_hand" (PARKING);
    a trained model: "to_start" (PARKING, on the way to its start pose), then "thinking" (POLICY,
    waits for the first plan) and "running" (POLICY, ends by itself after ``duration_s``);
    recording (user-paced, no reset timer):
      "approach"   RECORDING  ramp to the leader, nothing recorded
      "ready"      RESETTING  waits for the user (record_next) as long as needed, teleop runs
      "countdown"  RESETTING  ``duration_s`` seconds before recording starts, nothing recorded
      "recording"  RECORDING  frames are recorded; ends by itself after ``duration_s``
      "review"     RESETTING  a finished take waits for a decision (``record_start`` with
                              ``review``): record_next keeps it, record_rerecord discards it
      "saving"     SAVING     episode written in the background, follower keeps following
      "finalizing" SAVING     closing the dataset, then IDLE

    The clock: ``elapsed_s`` was measured at snapshot time ``t`` (wall clock of the status message);
    ``timer_running`` tells the client it may extrapolate ``elapsed_s`` between messages.
    """

    dataset: str | None = None
    task: str | None = None
    episode: int | None = None  # 0-based index of the episode being recorded / saved / next
    episodes_total: int | None = None
    episodes_saved: int | None = None
    frame: int | None = None  # frames in the current episode buffer
    elapsed_s: float | None = None  # time spent in the current phase
    duration_s: float | None = None  # planned length of the current phase (None = open-ended)
    timer_running: bool = False  # elapsed_s is advancing (countdown / recording / saving)
    phase: str | None = None
    phase_token: str | None = None  # identifies this visit to a recording phase
    min_frames_to_save: int | None = None
    save_elapsed_s: float | None = None
    next_queued: bool = False  # "next" pressed while saving: countdown starts after the save
    countdown_s: float | None = None
    stop_requested: bool | None = None
    last_episode: EpisodeStats | None = None  # the newest saved episode
    take: EpisodeStats | None = None  # the finished take that waits in "review"
    redone: int | None = None  # takes of this session that the person discarded
    cube_in_bin: bool | None = None  # now; None on a real arm or when it is not known
    failed_takes: int | None = None  # not kept by ``only_successes``; None without that option


class RestStatus(BaseModel):
    """Saved rest pose (devices/<name>.rest.yaml)."""

    available: bool = False  # a rest pose file exists
    valid: bool = False  # ...and it was saved with the current calibration (sha matches)
    saved_at: str | None = None
    positions: dict[str, float] = Field(default_factory=dict)


class ModelStatus(BaseModel):
    """The trained model that is loaded, and how its last run ended."""

    model: str | None = None  # id of its training
    name: str | None = None
    state: Literal["none", "loading", "ready", "failed"] = "none"
    message: str | None = None  # why it failed, or why the last run ended early
    device: str | None = None  # what it runs on, for example "mps"
    answer_ms: float | None = None  # how long its last answer took
    at_start: bool = False  # the arm is where the recordings began
    # why `policy_start` would be refused now, although a model is ready
    start_problem: Literal["calibration", "camera", "not_at_start"] | None = None
    attempt: str | None = None  # the last run that moved the arm: its result can be noted
    attempt_end: Literal["time", "stop", "estop", "problem"] | None = None
    attempt_s: float | None = None
    # `trial` of its `policy_start`: the id of an evaluation round and the number of the try
    attempt_trial: str | None = None
    attempt_seed: int | None = None  # where the simulated objects were
    attempt_by: str | None = None  # the AI app that asked for it; None: a person did
    attempt_trying: bool = False  # true when the run started on a temporary simulated table


class ReplayStatus(BaseModel):
    """The recorded episode that can be played on the simulated arm."""

    id: str | None = None  # `replay_home` and `replay_start` name it
    dataset: str | None = None
    dataset_id: str | None = None
    episode: int | None = None  # counted from 0
    seconds: float | None = None
    source: Literal["sim", "real", "mock"] | None = None
    scene: str | None = None  # the scene of a simulated episode, by name
    at_start: bool = False  # the arm is where the episode began
    # what is not as it was recorded: another scene, another turn of the gripper, the cube in
    # another place; or there are no objects, only the arm moves
    notes: list[Literal["scene", "gripper", "cube", "no_objects"]] = Field(default_factory=list)
    ended: Literal["time", "stop", "estop", "problem"] | None = None  # the last time it was played
    message: str | None = None  # why it ended early


class AssistantStatus(BaseModel):
    """What AI apps may do with the simulated arm, and what the last movement of one came to."""

    # A person allows it with `assistant_allow`. It ends when their tab gives up control or closes,
    # at an emergency stop, when a try of an evaluation round starts and with another arm.
    allowed: bool = False
    grant: int | None = None  # which permission this is, or was: each one has a number of its own
    moving: str | None = None  # the name of the AI app that moves the arm now
    call: str | None = None  # the call that moved it last
    ended: Literal["done", "stop", "estop", "problem"] | None = None  # how that ended
    message: str | None = None


class CameraStatus(BaseModel):
    fps: float | None = None  # JPEG output rate
    age_ms: float | None = None  # primary recording camera capture age (not JPEG age)
    preview_age_ms: float | None = None
    preview_watched: bool | None = None  # a live stream is subscribed; None on older agents
    preview_stale: bool = False
    preview: str = "off"
    preview_view: Literal["table", "recorded"] = "recorded"
    preview_angle: Literal["behind", "side", "top"] = "behind"
    preview_capture_age_ms: float | None = None  # selected view, independently of recording
    preview_fps: float | None = None  # selected upper limit of the normal mode
    preview_width: int | None = None  # JPEG width in pixels
    problem: str | None = None  # camera not open or silent; `camera_reconnect` may fix it


class CameraKeyStatus(BaseModel):
    """One configured camera, by the name in the device file (``cameras:`` key)."""

    primary: bool = False  # primary recording camera; ``StatusSnapshot.camera`` describes it
    age_ms: float | None = None  # age of its newest capture; None: no frame yet or not open
    problem: str | None = None  # silent for seconds: the camera needs attention
    ready: bool = False  # newest capture is fresh enough for a recording observation (200 ms)
    # Live pictures per second; None: nobody looks (the primary one: ``StatusSnapshot.camera.fps``)
    preview_fps: float | None = None
    # Of a simulated camera: which one of the scene it is, as in `/api/scene3d`, and the width and
    # height of its pictures. The panel can draw what it sees; what is recorded comes from here.
    source: str | None = None
    size: tuple[int, int] | None = None


class HostStatus(BaseModel):
    """CPU load of the device running the agent (armlab/sysload.py)."""

    cpu_agent_pct: float | None = None  # agent process, 100 = one core (like top)
    cpu_total_pct: float | None = None  # whole device, share of all cores; None off Linux
    cpu_cores: int | None = None
    temp_c: float | None = None  # hottest processor sensor in deg C; None where unreadable
    disk_free_gb: float | None = None  # where recordings are written


class HealthSampleStatus(BaseModel):
    age_ms: float | None = None
    suspect_joints: list[str] = Field(default_factory=list)
    live: bool = False


class SwitchStatus(BaseModel):
    """The way from the real arm to the simulated one or back, or to another simulated scene
    (``POST /api/target``).

    How it ended is kept until the next command.
    """

    id: str
    to: Literal["sim", "real"]
    step: Literal["stopping", "parking", "releasing", "starting", "connecting", "done", "failed"]
    message: str | None = None  # why it failed
    scene: str | None = None  # the arm stays the simulated one and gets this scene
    temporary: bool = False  # a checked copy will be on the table


class StatusSnapshot(BaseModel):
    type: Literal["status"] = "status"
    v: int = SCHEMA_VERSION
    t: float = Field(default_factory=time.time)
    seq: int = 0
    state: State = State.DISCONNECTED
    mode: Literal["setup", "run"] = "run"
    sim: bool = False
    mock: bool = False  # the demo device: no hardware
    # How often Stop or E-STOP was pressed, by anyone. A panel that sends the next step by itself
    # passes the number it knows to `policy_home` and `policy_start`: another one refuses them.
    stops: int = 0
    sim_gripper_turn: int | None = None  # degrees; None with a real arm
    sim_scene: str | None = None  # "cube", "pencil" or a scene of the user; None with a real arm
    sim_scene_revision: str | None = None  # version of the user's scene that is used
    sim_scene_trying: bool = False
    sim_scene_previous: str | None = None
    sim_scene_undo: str | None = None
    # Whether the simulated object is in its place now; None with a real arm or when not known
    sim_success: bool | None = None
    sim_scene_id: str | None = None  # changes with everything that is in the scene
    # Seed of the last `sim_reset` while the arm has not moved since; None until the objects are
    # in their place and every camera picture shows it
    sim_seed: int | None = None
    transitioning: bool = False
    switch: SwitchStatus | None = None
    generation: int = 0
    hz: float | None = None
    worker_stale: bool = False
    failure_hint: FailureHint | None = None
    message: str | None = None
    # {"follower": {joint: value}, "leader": {joint: value}}
    joints: dict[str, dict[str, float]] = Field(default_factory=dict)
    # The simulated arm is connected without the leader arm of its device, which was not plugged
    # in: the panel moves it, and `sim_leader` connects the leader later. Never with a real arm.
    leader_missing: bool = False
    # {joint: [lowest, highest]} that `sim_joints` can ask for; empty with a real arm
    movable: dict[str, list[float]] = Field(default_factory=dict)
    # {"follower": {joint: degC}, "leader": {...}}
    temp_c: dict[str, dict[str, float]] = Field(default_factory=dict)
    # {"follower": volts, "leader": volts}
    voltage_v: dict[str, float | None] = Field(default_factory=dict)
    health_samples: dict[str, HealthSampleStatus] = Field(default_factory=dict)
    calibration: dict[str, CalibrationStatus] = Field(default_factory=dict)
    # job.phase: "approach" (teleop ramp), "follow" (teleop), "parking" (going to rest pose)
    job: JobStatus = Field(default_factory=JobStatus)
    rest: RestStatus = Field(default_factory=RestStatus)
    policy: ModelStatus = Field(default_factory=ModelStatus)
    replay: ReplayStatus = Field(default_factory=ReplayStatus)
    assistant: AssistantStatus = Field(default_factory=AssistantStatus)
    # follower torque currently enabled (None when disconnected)
    torque: bool | None = None
    camera: CameraStatus = Field(default_factory=CameraStatus)
    # Every configured camera by name (empty while disconnected); `camera` is the primary one.
    cameras: dict[str, CameraKeyStatus] = Field(default_factory=dict)
    host: HostStatus = Field(default_factory=HostStatus)
    # {"follower": True, "leader": False}: the arm's USB adapter (device path) exists. Says
    # nothing about motor power; "connect" checks that.
    ports: dict[str, bool] = Field(default_factory=dict)
    clients: int = 0
    versions: dict[str, str | None] = Field(default_factory=dict)
    # Free-form measurements, e.g. {"estop_latency_ms": 3.2, "tick_p99_ms": 1.1}
    metrics: dict[str, float | None] = Field(default_factory=dict)


class PanelStatus(StatusSnapshot):
    """What `/ws` sends to a panel tab: the snapshot and who has control."""

    operator: bool = False  # this tab has control
    control_free: bool = False  # nobody has


class CameraWant(BaseModel):
    width: int = Field(ge=160, le=1280)
    fps: int = Field(ge=1, le=30)


class LiveWant(BaseModel):
    """What a tab wants to see on `/ws/live`. Each message replaces the one before."""

    cameras: dict[str, CameraWant] = Field(default_factory=dict)
    joints: int = Field(default=0, ge=0, le=30)  # messages per second, 0: none


class RobotJoint(BaseModel):
    name: str
    title: str
    group: Literal["arm", "gripper", "base"]
    unit: Literal["deg", "percent", "m_s", "deg_s"]


class RobotDescription(BaseModel):
    """`GET /api/robot` (armlab/robots.py)."""

    kind: str
    title: str
    joints: list[RobotJoint]
    model3d: str | None
    can: list[str]
