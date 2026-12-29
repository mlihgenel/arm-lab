// Made by `npm run types` from armlab/protocol.py. Do not edit.

export type CommandType =
  | "connect"
  | "disconnect"
  | "teleop_start"
  | "stop"
  | "estop"
  | "estop_reset"
  | "rest_save"
  | "rest_go"
  | "park"
  | "calib_write"
  | "record_start"
  | "record_next"
  | "record_rerecord"
  | "record_stop"
  | "replay_home"
  | "replay_start"
  | "policy_home"
  | "policy_start"
  | "preview_set"
  | "sim_gripper"
  | "sim_scene"
  | "sim_reset"
  | "sim_joints"
  | "sim_leader"
  | "sim_play"
  | "assistant_allow"
  | "camera_reconnect";
export type ErrorCode =
  "schema" | "range" | "busy" | "version" | "internal" | "cancelled" | "stale_phase" | "unsupported";
export type FailureHint =
  "arm_missing" | "link_lost" | "sim_lost" | "overtemp" | "undervolt" | "calib_mismatch" | "port_swap" | "save_failed";

export interface Protocol {
  Command: Command;
  LiveWant: LiveWant;
  Ack: Ack;
  ErrorMsg: ErrorMsg;
  PendingCommand: PendingCommand;
  StatusSnapshot: StatusSnapshot;
  PanelStatus: PanelStatus;
  RobotDescription: RobotDescription;
}
export interface Command {
  type: CommandType;
  v?: number;
  id?: string;
  args?: {
    [k: string]: unknown;
  };
}
/**
 * What a tab wants to see on `/ws/live`. Each message replaces the one before.
 */
export interface LiveWant {
  cameras?: {
    [k: string]: CameraWant;
  };
  joints?: number;
}
export interface CameraWant {
  width: number;
  fps: number;
}
export interface Ack {
  type: "ack";
  v: number;
  id: string;
  cmd: string;
  t: number;
}
export interface ErrorMsg {
  type: "error";
  v: number;
  id: string;
  cmd: string;
  code: ErrorCode;
  message: string;
}
export interface PendingCommand {
  type: "pending";
  v: number;
  id: string;
  cmd: string;
}
export interface StatusSnapshot {
  type: "status";
  v: number;
  t: number;
  seq: number;
  state:
    | "DISCONNECTED"
    | "CONNECTING"
    | "IDLE"
    | "TELEOP"
    | "RECORDING"
    | "RESETTING"
    | "SAVING"
    | "REPLAY"
    | "PARKING"
    | "POLICY"
    | "ERROR"
    | "ESTOP";
  mode: "setup" | "run";
  sim: boolean;
  mock: boolean;
  stops: number;
  sim_gripper_turn: number | null;
  sim_scene: string | null;
  sim_scene_revision: string | null;
  sim_scene_trying: boolean;
  sim_scene_previous: string | null;
  sim_scene_undo: string | null;
  sim_success: boolean | null;
  sim_scene_id: string | null;
  sim_seed: number | null;
  transitioning: boolean;
  switch: SwitchStatus | null;
  generation: number;
  hz: number | null;
  worker_stale: boolean;
  failure_hint: FailureHint | null;
  message: string | null;
  joints: {
    [k: string]: {
      [k: string]: number;
    };
  };
  leader_missing: boolean;
  movable: {
    [k: string]: number[];
  };
  temp_c: {
    [k: string]: {
      [k: string]: number;
    };
  };
  voltage_v: {
    [k: string]: number | null;
  };
  health_samples: {
    [k: string]: HealthSampleStatus;
  };
  calibration: {
    [k: string]: CalibrationStatus;
  };
  job: JobStatus;
  rest: RestStatus;
  policy: ModelStatus;
  replay: ReplayStatus;
  assistant: AssistantStatus;
  torque: boolean | null;
  camera: CameraStatus;
  cameras: {
    [k: string]: CameraKeyStatus;
  };
  host: HostStatus;
  ports: {
    [k: string]: boolean;
  };
  clients: number;
  versions: {
    [k: string]: string | null;
  };
  metrics: {
    [k: string]: number | null;
  };
}
/**
 * The way from the real arm to the simulated one or back, or to another simulated scene
 * (``POST /api/target``).
 *
 * How it ended is kept until the next command.
 */
export interface SwitchStatus {
  id: string;
  to: "sim" | "real";
  step: "stopping" | "parking" | "releasing" | "starting" | "connecting" | "done" | "failed";
  message: string | null;
  scene: string | null;
  temporary: boolean;
}
export interface HealthSampleStatus {
  age_ms: number | null;
  suspect_joints: string[];
  live: boolean;
}
export interface CalibrationStatus {
  id: string | null;
  match: boolean | null;
  sha256: string | null;
  diff: {
    [k: string]: {
      [k: string]: number[];
    };
  };
}
/**
 * Current job. ``phase``:
 * teleop: "approach" | "follow"; rest/park: "parking"; `sim_joints`: "by_hand" (PARKING);
 * a trained model: "to_start" (PARKING, on the way to its start pose), then "thinking" (POLICY,
 * waits for the first plan) and "running" (POLICY, ends by itself after ``duration_s``);
 * recording (user-paced, no reset timer):
 *   "approach"   RECORDING  ramp to the leader, nothing recorded
 *   "ready"      RESETTING  waits for the user (record_next) as long as needed, teleop runs
 *   "countdown"  RESETTING  ``duration_s`` seconds before recording starts, nothing recorded
 *   "recording"  RECORDING  frames are recorded; ends by itself after ``duration_s``
 *   "review"     RESETTING  a finished take waits for a decision (``record_start`` with
 *                           ``review``): record_next keeps it, record_rerecord discards it
 *   "saving"     SAVING     episode written in the background, follower keeps following
 *   "finalizing" SAVING     closing the dataset, then IDLE
 *
 * The clock: ``elapsed_s`` was measured at snapshot time ``t`` (wall clock of the status message);
 * ``timer_running`` tells the client it may extrapolate ``elapsed_s`` between messages.
 */
export interface JobStatus {
  dataset: string | null;
  task: string | null;
  episode: number | null;
  episodes_total: number | null;
  episodes_saved: number | null;
  frame: number | null;
  elapsed_s: number | null;
  duration_s: number | null;
  timer_running: boolean;
  phase: string | null;
  phase_token: string | null;
  min_frames_to_save: number | null;
  save_elapsed_s: number | null;
  next_queued: boolean;
  countdown_s: number | null;
  stop_requested: boolean | null;
  last_episode: EpisodeStats | null;
  take: EpisodeStats | null;
  redone: number | null;
  cube_in_bin: boolean | null;
  failed_takes: number | null;
}
/**
 * How well one episode was recorded (also kept per episode in the dataset's sidecar).
 */
export interface EpisodeStats {
  index: number;
  frames: number;
  wall_s: number;
  dup_frames: number;
  late_ticks: number;
  max_tick_late_ms: number;
  camera_wait_max_ms: number;
  realtime_factor: number | null;
  timing_ok: boolean;
  still_joints: string[];
  success: boolean | null;
}
/**
 * Saved rest pose (devices/<name>.rest.yaml).
 */
export interface RestStatus {
  available: boolean;
  valid: boolean;
  saved_at: string | null;
  positions: {
    [k: string]: number;
  };
}
/**
 * The trained model that is loaded, and how its last run ended.
 */
export interface ModelStatus {
  model: string | null;
  name: string | null;
  state: "none" | "loading" | "ready" | "failed";
  message: string | null;
  device: string | null;
  answer_ms: number | null;
  at_start: boolean;
  start_problem: ("calibration" | "camera" | "not_at_start") | null;
  attempt: string | null;
  attempt_end: ("time" | "stop" | "estop" | "problem") | null;
  attempt_s: number | null;
  attempt_trial: string | null;
  attempt_seed: number | null;
  attempt_by: string | null;
  attempt_trying: boolean;
}
/**
 * The recorded episode that can be played on the simulated arm.
 */
export interface ReplayStatus {
  id: string | null;
  dataset: string | null;
  dataset_id: string | null;
  episode: number | null;
  seconds: number | null;
  source: ("sim" | "real" | "mock") | null;
  scene: string | null;
  at_start: boolean;
  notes: ("scene" | "gripper" | "cube" | "no_objects")[];
  ended: ("time" | "stop" | "estop" | "problem") | null;
  message: string | null;
}
/**
 * What AI apps may do with the simulated arm, and what the last movement of one came to.
 */
export interface AssistantStatus {
  allowed: boolean;
  grant: number | null;
  moving: string | null;
  call: string | null;
  ended: ("done" | "stop" | "estop" | "problem") | null;
  message: string | null;
}
export interface CameraStatus {
  fps: number | null;
  age_ms: number | null;
  preview_age_ms: number | null;
  preview_watched: boolean | null;
  preview_stale: boolean;
  preview: string;
  preview_view: "table" | "recorded";
  preview_angle: "behind" | "side" | "top";
  preview_capture_age_ms: number | null;
  preview_fps: number | null;
  preview_width: number | null;
  problem: string | null;
}
/**
 * One configured camera, by the name in the device file (``cameras:`` key).
 */
export interface CameraKeyStatus {
  primary: boolean;
  age_ms: number | null;
  problem: string | null;
  ready: boolean;
  preview_fps: number | null;
  source: string | null;
  size: [unknown, unknown] | null;
}
/**
 * CPU load of the device running the agent (armlab/sysload.py).
 */
export interface HostStatus {
  cpu_agent_pct: number | null;
  cpu_total_pct: number | null;
  cpu_cores: number | null;
  temp_c: number | null;
  disk_free_gb: number | null;
}
/**
 * What `/ws` sends to a panel tab: the snapshot and who has control.
 */
export interface PanelStatus {
  type: "status";
  v: number;
  t: number;
  seq: number;
  state:
    | "DISCONNECTED"
    | "CONNECTING"
    | "IDLE"
    | "TELEOP"
    | "RECORDING"
    | "RESETTING"
    | "SAVING"
    | "REPLAY"
    | "PARKING"
    | "POLICY"
    | "ERROR"
    | "ESTOP";
  mode: "setup" | "run";
  sim: boolean;
  mock: boolean;
  stops: number;
  sim_gripper_turn: number | null;
  sim_scene: string | null;
  sim_scene_revision: string | null;
  sim_scene_trying: boolean;
  sim_scene_previous: string | null;
  sim_scene_undo: string | null;
  sim_success: boolean | null;
  sim_scene_id: string | null;
  sim_seed: number | null;
  transitioning: boolean;
  switch: SwitchStatus | null;
  generation: number;
  hz: number | null;
  worker_stale: boolean;
  failure_hint: FailureHint | null;
  message: string | null;
  joints: {
    [k: string]: {
      [k: string]: number;
    };
  };
  leader_missing: boolean;
  movable: {
    [k: string]: number[];
  };
  temp_c: {
    [k: string]: {
      [k: string]: number;
    };
  };
  voltage_v: {
    [k: string]: number | null;
  };
  health_samples: {
    [k: string]: HealthSampleStatus;
  };
  calibration: {
    [k: string]: CalibrationStatus;
  };
  job: JobStatus;
  rest: RestStatus;
  policy: ModelStatus;
  replay: ReplayStatus;
  assistant: AssistantStatus;
  torque: boolean | null;
  camera: CameraStatus;
  cameras: {
    [k: string]: CameraKeyStatus;
  };
  host: HostStatus;
  ports: {
    [k: string]: boolean;
  };
  clients: number;
  versions: {
    [k: string]: string | null;
  };
  metrics: {
    [k: string]: number | null;
  };
  operator: boolean;
  control_free: boolean;
}
/**
 * `GET /api/robot` (armlab/robots.py).
 */
export interface RobotDescription {
  kind: string;
  title: string;
  joints: RobotJoint[];
  model3d: string | null;
  can: string[];
}
export interface RobotJoint {
  name: string;
  title: string;
  group: "arm" | "gripper" | "base";
  unit: "deg" | "percent" | "m_s" | "deg_s";
}
