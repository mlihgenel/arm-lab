"use strict";

const T = {
  title: "arm-lab",
  estop: "EMERGENCY STOP",
  connected: "connected",
  disconnected: "disconnected",
  connLost: "Connection lost — reconnecting…",
  waitingStatus: "Waiting for the current status from the device…",
  lastStatus: "Showing the last received status.",
  cmdPending: "Waiting for the command result…",
  cmdUnknown: "Command result not received. Check the device status before sending it again.",
  estopActive: "Emergency stop active. Motion commands are locked.",
  unlock: "Unlock",
  cameraReconnect: "Reconnect camera",
  joints: "Joints",
  follower: "follower",
  leader: "leader",
  jobs: "Jobs",
  connect: "Connect",
  teleopStart: "Start teleop",
  stop: "Stop",
  stopDiscard: "Stop and discard the current episode",
  disconnect: "Disconnect",
  confirmDisconnect: "The arm will go limp. Move it to the rest pose first?",
  parkAndDisconnect: "Park and disconnect",
  disconnectNow: "Disconnect now",
  parkOnlyIdle: "After an EMERGENCY STOP or an error the arm is not moved automatically: disconnect directly.",
  portRole: { follower: "Follower USB", leader: "Leader USB" },
  portPresent: "plugged in",
  portMissing: "not plugged in",
  restSave: "Save rest pose",
  confirmRestSave: "The follower's current pose will be saved as the rest pose.",
  yesSave: "Yes, save",
  restGo: "Go to rest pose",
  park: "Park",
  parkTitle: "Moves to the rest pose, turns torque off and disconnects",
  needRest: "Save a rest pose first",
  restPose: "Rest pose",
  restSaved: "saved",
  restMissing: "not saved",
  restStale: "calibration changed, save it again",
  torque: "Torque",
  torqueOn: "on",
  torqueOff: "off",
  phaseApproach: "Follower is slowly approaching the leader's pose…",
  phaseParking: "Moving to the rest pose…",
  phaseFollow: "Teleop: following",
  cancel: "Cancel",
  log: "Log",
  health: "Health",
  voltage: "V",
  hottest: "Hottest servo",
  suspectReadings: "Suspect readings",
  lastMeasurement: "last measurement",
  calibration: "Calibration",
  none: "—",
  netError: "Could not reach the server",
  errorPrefix: "Error",
  ok: "ok",
  arm: "arm",
  joint: "joint",
  field: "field",
  fileValue: "file",
  motorValue: "motor",
  calibDiff: "File / motor differences",
  calibWrite: "Write the calibration file to the motors",
  confirmCalibWrite: "The calibration on the motors will be replaced with the one from the file. Continue?",
  yesWrite: "Yes, write",
  camera: "Camera",
  camNoFrame: "No camera image",
  camStale: "Waiting for a fresh preview",
  camOff: "Camera off",
  camNotConnected: "Camera not connected",
  camSnapshot: "Snapshot",
  camSnapshotTitle: "Open a single frame in a new tab",
  previewLabel: "Preview",
  frameAge: "camera frame age",
  previewAge: "preview frame age",
  previewOff: "Off",
  previewRate: "Preview rate",
  previewRateTitle: "Preview rate (fps). A lower rate reduces CPU load and bandwidth on the edge device; it does not affect dataset recording.",
  previewWidth: "Preview width",
  previewWidthTitle: "Preview width (pixels). 640 looks sharper but uses more CPU and bandwidth; it does not affect dataset recording.",
  cpuAgent: "CPU agent",
  cpuDevice: "device",
  cpuCores: "cores",
  cpuTitle: "CPU usage on the edge device. Agent: the arm-lab process (100 = one core, like top). Device: share of the total across all cores (Linux only).",
  versions: "Versions",
  // --- recording ---
  record: "Recording",
  datasetName: "Dataset name",
  datasetHint: "lowercase letters, digits, _ and - (max 64 characters, starts with a letter or digit)",
  datasetBad: "Invalid name: only lowercase letters, digits, _ and - (starts with a letter or digit, max 64)",
  datasetExists: "A dataset with this name already exists",
  taskLabel: "Task description",
  taskBad: "Task must be 1–200 characters",
  episodesLabel: "Number of episodes",
  episodeSLabel: "Episode duration (s)",
  countdownSLabel: "Countdown (s)",
  countdownHint: "0 = off",
  rangeBad: (lo, hi) => `Must be between ${lo} and ${hi}`,
  recordStart: "Start recording",
  // primary button label per phase
  nextLabels: {
    ready: (n) => `▶ Start episode ${n}`,
    countdown: () => "Start now",
    recording: () => "Finish episode",
    saving: () => "Queue next",
  },
  nextFallback: "Next",
  recordRerecord: "Re-record",
  confirmRerecord: "This episode will be discarded and recorded again.",
  yesRerecord: "Yes, re-record",
  recordStop: "Finish recording",
  recordStopSave: "Save episode and finish",
  recordStopShort: "Finish recording (episode still too short)",
  recordStopTitle: "While recording: this episode is saved (if ≥1 s) and the dataset is closed",
  confirmStop: "Finish the recording? The dataset will be closed.",
  confirmStopRecording: "The current episode will be saved (if ≥1 s) and the dataset will be closed.",
  yesStop: "Yes, finish",
  stopRecordingTitle: "During recording: the current episode is discarded and the dataset is closed",
  recDot: "● REC",
  episodeProgress: (n, total, saved) => `Episode ${n}/${total} · saved ${saved}`,
  frames: "recorded frames",
  seconds: "s",
  recPhases: {
    approach: "Approaching",
    ready: "Ready",
    countdown: "Countdown",
    recording: "RECORDING",
    saving: "Saving",
    finalizing: "Finishing",
  },
  approachText: "Approaching",
  readyText: "Ready — press Enter / ▶ Start to begin",
  recTime: (e, d) => `${e} / ${d} s`,
  savingText: (s) => `Saving (${s} s) — follower is following`,
  nextQueued: "Next queued",
  finalizingText: "Closing the dataset…",
  stopRequested: "Recording will finish.",
  keyLegend: "Enter/→ start-next · ← re-record · Esc finish · Space EMERGENCY STOP",
  soundOn: "Sound: on",
  soundOff: "Sound: off",
  soundTitle: "Countdown and recording audio cues",
  defaultTaskSlug: "task",
  // --- datasets ---
  datasets: "Datasets",
  refresh: "Refresh",
  noDatasets: "No datasets",
  datasetsError: "Could not load datasets",
  colName: "name",
  colEpisodes: "episodes",
  colFrames: "frames",
  colFps: "fps",
  colCameras: "cameras",
  colTask: "task",
  colDate: "date",
  colRoot: "source",
  colCalib: "calibration",
  calibSame: "matches",
  calibOther: "differs",
  calibNote: "Compared with the calibration of the arms now connected.",
  rootKinds: { write: "writable", read: "read-only" },
  datasetStates: { in_progress: "Open session", incomplete: "Recording not completed" },
  // status.failure_hint -> user-facing explanation
  hints: {
    port_swap: "The ports may be swapped: check the ports in your device file (armlab doctor).",
    calib_mismatch: "The calibration file does not match the motors; see the differences below.",
    undervolt: "Supply voltage is low: check the power adapter.",
    overtemp: "A servo overheated.",
    link_lost: "Hardware/worker not responding.",
  },
  // ErrorMsg.code -> user-facing explanation
  errors: {
    unsupported: "This feature is not available yet",
    busy: "Not allowed in the current state",
  },
  // --- pose / health panels ---
  pose: "Arm pose",
  poseNote: "Schematic side view; the drawing is approximate.",
  poseEmpty: "The arm pose is drawn here once connected",
  delta: "diff",
  pan: "Base",
  roll: "Wrist roll",
  gripperOpen: "Gripper",
  jointLabels: {
    shoulder_pan: "Base rotation", shoulder_lift: "Shoulder", elbow_flex: "Elbow",
    wrist_flex: "Wrist", wrist_roll: "Wrist roll", gripper: "Gripper",
  },
  stateText: {
    DISCONNECTED: "Disconnected", CONNECTING: "Connecting", IDLE: "Ready", TELEOP: "Teleop",
    RECORDING: "Recording", RESETTING: "Reset", SAVING: "Saving", REPLAY: "Replay",
    PARKING: "Parking", ERROR: "Error", ESTOP: "Emergency stop",
  },
  tempScale: (warn, stop) => `warn ${warn} °C · stop ${stop} °C`,
  voltScale: (warn, stop) => `warn ${warn} V · stop ${stop} V`,
};

// --- schematic arm (side view) ---------------------------------------------------------------
// LeRobot body joints are degrees from the middle of the calibrated range (gripper 0..100). At 0
// the SO-101 stands roughly in its calibration pose: upper arm vertical, forearm horizontal,
// wrist straight. For drawing only; never used for control.
const POSE_DEG_PER_UNIT = 1; // body joints arrive in degrees
const POSE_LINKS = [104, 122, 70]; // upper arm, forearm, wrist->gripper (px, ~SO-101 proportions)
const POSE_BASE = { x: 236, y: 226 }; // shoulder axis in the 440x280 viewBox
const SAFETY_DEFAULTS = {
  temperature_c: { warn: 65, stop: 70 },
  voltage_v: { follower: { warn: 11.0, stop: 10.5 }, leader: { warn: 4.6, stop: 4.3 } },
};

function posePoints(j) {
  if (!Number.isFinite(j?.shoulder_lift) || !Number.isFinite(j?.elbow_flex)) return null;
  const k = POSE_DEG_PER_UNIT;
  const wrist = Number.isFinite(j.wrist_flex) ? j.wrist_flex : 0;
  // Direction of each link, degrees clockwise from straight up; forward is +x.
  const dirs = [j.shoulder_lift * k, j.shoulder_lift * k + 90 + j.elbow_flex * k];
  dirs.push(dirs[1] + wrist * k);
  const pts = [{ x: POSE_BASE.x, y: POSE_BASE.y, dir: 0 }];
  dirs.forEach((d, i) => {
    const r = (d * Math.PI) / 180;
    const p = pts[pts.length - 1];
    pts.push({ x: p.x + POSE_LINKS[i] * Math.sin(r), y: p.y - POSE_LINKS[i] * Math.cos(r), dir: d });
  });
  return pts;
}

function posePath(points) {
  return points ? points.map((p, i) => `${i ? "L" : "M"}${p.x.toFixed(1)} ${p.y.toFixed(1)}`).join(" ") : "";
}

// Two jaws at the tool end, with the opening set by the gripper (0 closed .. 100 open).
function jawPath(points, gripper) {
  if (!points) return "";
  const open = 6 + Math.max(0, Math.min(100, Number.isFinite(gripper) ? gripper : 0)) * 0.32;
  const tip = points[3];
  const jaw = (sign) => {
    const r = ((tip.dir + sign * open) * Math.PI) / 180;
    return `M${tip.x.toFixed(1)} ${tip.y.toFixed(1)} l${(30 * Math.sin(r)).toFixed(1)} ${(-30 * Math.cos(r)).toFixed(1)}`;
  };
  return `${jaw(-1)} ${jaw(1)}`;
}

function dialAngle(value) {
  return Number.isFinite(value) ? value * POSE_DEG_PER_UNIT : 0;
}

// Mirror of armlab/state.py ALLOWED (+ ALWAYS_ALLOWED stop/estop).
const ALWAYS_ALLOWED = ["stop", "estop"];
const ALLOWED = {
  DISCONNECTED: ["connect"],
  CONNECTING: [],
  IDLE: ["disconnect", "teleop_start", "rest_save", "rest_go", "park", "calib_write",
    "record_start", "preview_set", "camera_reconnect"],
  TELEOP: ["preview_set"],
  RECORDING: ["record_next", "record_rerecord", "record_stop", "preview_set"],
  RESETTING: ["record_next", "record_stop", "preview_set", "camera_reconnect"],
  SAVING: ["record_next", "record_stop", "preview_set"],
  REPLAY: ["preview_set"],
  PARKING: [],
  ERROR: ["connect", "disconnect", "calib_write", "preview_set"],
  ESTOP: ["estop_reset", "disconnect"],
};
const BADGE = {
  IDLE: "green", TELEOP: "green", RECORDING: "blue", REPLAY: "blue",
  SAVING: "yellow", RESETTING: "yellow", PARKING: "yellow", ERROR: "red", ESTOP: "red",
};
const ARMS = ["follower", "leader"];
const DIAL_JOINTS = ["shoulder_pan", "wrist_roll"];
const SNAPSHOT_URL = "/api/camera/snapshot.jpg";
const STREAM_URL = "/api/camera.mjpg";
const PREVIEW_MODES = ["off", "low", "normal"];
// Rate segment: "2" is the server's low mode, the others limit the normal mode.
const PREVIEW_CHOICES = [
  { key: "off", mode: "off" },
  { key: "2", mode: "low" },
  { key: "10", mode: "normal", fps: 10 },
  { key: "15", mode: "normal", fps: 15 },
  { key: "30", mode: "normal", fps: 30 },
];
const PREVIEW_WIDTHS = [320, 640];
const CAM_RETRY_MS = 2000;
// Must match the server-side dataset name check (record_start).
const DATASET_RE = /^[a-z0-9][a-z0-9_-]{0,63}$/;
const DATASETS_URL = "/api/datasets";
const RECORD_STATES = ["RECORDING", "RESETTING", "SAVING"];
const FORM_KEY = "armlab.recordForm";
const FORM_LIMITS = { episodes: [1, 500], episode_s: [1, 600], countdown_s: [0, 10] };
const AUDIO_KEY = "armlab.audio";

function defaultDatasetName() {
  const d = new Date();
  const p = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}${p(d.getMonth() + 1)}${p(d.getDate())}_${T.defaultTaskSlug}`;
}

function loadForm() {
  // Only these keys are read back, so fields of older saved forms (e.g. the removed reset_s) drop out.
  const form = { dataset: defaultDatasetName(), task: "", episodes: 5, episode_s: 20, countdown_s: 3 };
  try {
    const saved = JSON.parse(localStorage.getItem(FORM_KEY) || "null");
    if (saved && typeof saved === "object") {
      for (const k of Object.keys(form)) {
        if (typeof saved[k] === typeof form[k]) form[k] = saved[k];
      }
    }
  } catch (e) { /* ignore broken storage */ }
  return form;
}
const RECONNECT_S = [1, 2, 5];
// The heartbeat answers the agent's ~10 Hz status pushes instead of running on its own timer:
// browsers throttle timers in background tabs (Chrome to once a minute after a while), and a
// setInterval ping then went quiet long enough for the agent to drop the socket every ~13 s.
const PING_MS = 500;
const STATUS_TIMEOUT_MS = 2000;
const COMMAND_RESULT_WAIT_MS = 20000;
let sock = null; // the one live WebSocket (kept outside Alpine's reactive proxy)
let sockSeq = 0;
let lastPingAt = 0; // performance.now() of the last heartbeat sent on `sock`
let logId = 0;
// The one MJPEG <img> connection, driven imperatively (never via a reactive :src binding) so an
// Alpine re-render can never leave a second stream open.
let camSrc = ""; // URL currently attached to the <img>, "" when detached
let camRetryTimer = null;

// --- smoothed recording clock (non-reactive; rendered by one requestAnimationFrame loop) -------
// Updated on every status message; the rAF loop extrapolates elapsed_s between messages while
// job.timer_running, so the countdown / progress bar / saving timer move smoothly.
const clock = {
  active: false, // a recording job is shown
  key: null, // phase + episode; a change resets the clock (never animates backwards)
  phase: null,
  elapsed: 0,
  rx: 0, // performance.now() when elapsed was received
  running: false,
  duration: null,
  frame: 0,
  lastShown: 0, // monotonic within one key
  fired: new Set(), // audio cues already played for this key
};
let rafStarted = false;
const rendered = new WeakMap(); // element -> last values written, including recreated x-for rows

const telemetry = {
  target: {},
  shown: { follower: Object.create(null), leader: Object.create(null) },
  names: [],
  lastFrame: null,
};
const TELEMETRY_TAU_MS = 80;
// Guarded: the panel module is also loaded outside a browser by tests (tests/test_web_static.py).
const reducedMotion = typeof matchMedia === "function"
  ? matchMedia("(prefers-reduced-motion: reduce)") : { matches: false };

const templateValues = new WeakMap();

function memoized(source, key, compute, dependency) {
  let values = templateValues.get(source);
  if (!values) {
    values = new Map();
    templateValues.set(source, values);
  }
  const entry = values.get(key);
  if (entry && entry.dependency === dependency) return entry.value;
  const value = compute();
  values.set(key, { dependency, value });
  return value;
}

function jointNames(joints) {
  return Object.keys({ ...joints?.follower, ...joints?.leader });
}

function jointPercent(value) {
  return Math.max(0, Math.min(100, (value + 100) / 2));
}

function jointText(value) {
  return Number.isFinite(value) ? value.toFixed(1) : T.none;
}

function jointDiff(follower, leader) {
  return Number.isFinite(follower) && Number.isFinite(leader) ? follower - leader : null;
}

function jointDiffText(diff) {
  return diff === null ? T.none : `${diff >= 0 ? "+" : "−"}${Math.abs(diff).toFixed(1)}`;
}

function updateTelemetry(joints) {
  telemetry.target = joints || {};
  telemetry.names = jointNames(joints);
  for (const arm of ARMS) {
    const target = telemetry.target[arm];
    const shown = telemetry.shown[arm];
    for (const name of Object.keys(shown)) {
      if (!Number.isFinite(target?.[name])) delete shown[name];
    }
  }
}

function refreshSnapshot(status, next) {
  // The server can update stale-worker notices and sample age without publishing a new seq.
  for (const key of ["worker_stale", "failure_hint", "message"]) {
    if (next[key] !== status[key]) status[key] = next[key];
  }
  const samples = next.health_samples;
  if (Object.entries(samples || {}).some(([arm, sample]) => {
    const previous = status.health_samples?.[arm];
    return sample.age_ms !== previous?.age_ms || sample.live !== previous?.live;
  })) {
    status.health_samples = samples;
  }
}

function clockShown(now) {
  if (!clock.running) return clock.elapsed;
  const cap = typeof clock.duration === "number" ? clock.duration : Infinity;
  const v = Math.min(cap, clock.elapsed + (now - clock.rx) / 1000);
  clock.lastShown = Math.max(clock.lastShown, v);
  return clock.lastShown;
}

function freezeClock() {
  clock.elapsed = clockShown(performance.now());
  clock.running = false;
}

function changedElement(id, property, value) {
  const el = document.getElementById(id);
  if (!el) return null;
  let values = rendered.get(el);
  if (!values) {
    values = {};
    rendered.set(el, values);
  }
  if (values[property] === value) return null;
  values[property] = value;
  return el;
}

function setText(id, text) {
  const el = changedElement(id, "text", text);
  if (el) el.textContent = text;
}

function setStyle(id, property, value) {
  const el = changedElement(id, property, value);
  if (el) el.style[property] = value;
}

function setAttr(id, property, value) {
  const el = changedElement(id, property, value);
  if (el) el.setAttribute(property, value);
}

function renderTelemetry(now) {
  const dt = telemetry.lastFrame === null ? 0 : Math.max(0, now - telemetry.lastFrame);
  telemetry.lastFrame = now;
  const blend = reducedMotion.matches ? 1 : -Math.expm1(-dt / TELEMETRY_TAU_MS);
  for (const arm of ARMS) {
    const target = telemetry.target[arm];
    const shown = telemetry.shown[arm];
    for (const name of telemetry.names) {
      const value = target?.[name];
      if (!Number.isFinite(value)) continue;
      const previous = shown[name] ?? value;
      const next = previous + (value - previous) * blend;
      shown[name] = Math.abs(value - next) < 0.001 ? value : next;
    }
    const points = posePoints(shown);
    setAttr(`pose-link-${arm}`, "d", posePath(points));
    setAttr(`pose-jaw-${arm}`, "d", jawPath(points, shown.gripper));
    if (arm === "follower") {
      for (let i = 0; i < 3; i++) {
        setAttr(`pose-joint-${i}`, "cx", points ? points[i].x.toFixed(1) : "-100");
        setAttr(`pose-joint-${i}`, "cy", points ? points[i].y.toFixed(1) : "-100");
      }
    }
    for (const joint of DIAL_JOINTS) {
      setAttr(`dial-${joint}-${arm}`, "transform", `rotate(${dialAngle(shown[joint])})`);
    }
  }

  for (const name of telemetry.names) {
    const fv = telemetry.shown.follower[name];
    const lv = telemetry.shown.leader[name];
    const diff = jointDiff(fv, lv);
    const far = diff !== null && Math.abs(diff) >= 5;
    const row = changedElement(`strip-${name}`, "far", far);
    if (row) row.classList.toggle("far", far);
    setStyle(`strip-fill-${name}`, "transform", `scaleX(${(fv ?? 0) / 100})`);
    setStyle(`strip-tick-${name}`, "visibility", lv === undefined ? "hidden" : "");
    if (lv !== undefined) setStyle(`strip-tick-${name}`, "transform", `translateX(${jointPercent(lv)}%)`);
    setText(`strip-f-${name}`, jointText(fv));
    setText(`strip-l-${name}`, jointText(lv));
    setText(`strip-d-${name}`, jointDiffText(diff));
  }
}

function renderFrame(now) {
  requestAnimationFrame(renderFrame);
  renderTelemetry(now);
  if (!clock.active) return; // cheap when not recording
  const shown = clockShown(now);
  const d = clock.duration;
  const remaining = typeof d === "number" ? Math.max(0, d - shown) : null;
  if (clock.phase === "countdown") {
    const n = remaining === null ? 0 : Math.max(1, Math.ceil(remaining - 1e-6));
    setText("rec-cd", String(n));
    if (clock.running) cueOnce(`cd${n}`, () => beep(660, 0.12));
  } else if (clock.phase === "recording") {
    const dText = typeof d === "number" ? d.toFixed(0) : T.none;
    setText("rec-time", T.recTime(shown.toFixed(1), dText));
    const pct = typeof d === "number" && d > 0 ? Math.min(100, (shown / d) * 100) : 0;
    setStyle("rec-fill", "width", `${pct.toFixed(1)}%`);
    if (clock.running && remaining !== null && remaining > 0) {
      const k = Math.ceil(remaining - 1e-6);
      if (k >= 1 && k <= 3) cueOnce(`tick${k}`, () => beep(990, 0.05, 0, 0.12));
    }
  } else if (clock.phase === "saving") {
    setText("rec-save", T.savingText(shown.toFixed(1)));
  }
}

// --- audio cues (WebAudio; the context is created on the first user gesture) ---------------
let audioCtx = null;
let audioEnabled = (() => {
  try { return localStorage.getItem(AUDIO_KEY) !== "off"; } catch (e) { return true; }
})();

function ensureAudio() {
  const Ctx = window.AudioContext || window.webkitAudioContext;
  if (!Ctx) return;
  try {
    if (!audioCtx) audioCtx = new Ctx();
    if (audioCtx.state === "suspended") audioCtx.resume();
  } catch (e) { /* audio unavailable */ }
}

function beep(freq, dur, delay = 0, vol = 0.2) {
  if (!audioEnabled || !audioCtx || audioCtx.state !== "running") return;
  const t0 = audioCtx.currentTime + delay;
  const osc = audioCtx.createOscillator();
  const gain = audioCtx.createGain();
  osc.type = "sine";
  osc.frequency.value = freq;
  gain.gain.setValueAtTime(0.0001, t0);
  gain.gain.exponentialRampToValueAtTime(vol, t0 + 0.01);
  gain.gain.exponentialRampToValueAtTime(0.0001, t0 + dur);
  osc.connect(gain).connect(audioCtx.destination);
  osc.start(t0);
  osc.stop(t0 + dur + 0.02);
}

// Each cue plays at most once per clock key (phase + episode).
function cueOnce(name, play) {
  if (clock.fired.has(name)) return;
  clock.fired.add(name);
  play();
}

// Called with every status message: update the clock and play phase-transition cues.
function updateClock(state, job) {
  const active = RECORD_STATES.includes(state) && Boolean(job.dataset);
  const phase = active ? job.phase || null : null;
  const key = active ? job.phase_token || `${phase}:${job.episode}` : null;
  const now = performance.now();
  const prevPhase = clock.phase;
  const prevKey = clock.key;
  if (key !== prevKey) {
    clock.fired = new Set();
    clock.lastShown = 0;
  }
  clock.active = active;
  clock.key = key;
  clock.phase = phase;
  clock.elapsed = typeof job.elapsed_s === "number" ? job.elapsed_s
    : typeof job.save_elapsed_s === "number" ? job.save_elapsed_s : 0;
  clock.rx = now;
  clock.running = Boolean(job.timer_running);
  clock.duration = typeof job.duration_s === "number" ? job.duration_s : null;
  if (key !== prevKey) {
    clock.lastShown = clock.elapsed;
    // Higher beep when recording starts (not when the page is opened mid-episode).
    if (phase === "recording" && prevKey !== null && clock.elapsed < 1) {
      cueOnce("start", () => beep(1320, 0.25));
    }
    // Two-tone beep when an episode ends (time up, ended early or stopped) - not on re-record.
    if (prevPhase === "recording" && (phase === "saving" || phase === "finalizing")) {
      cueOnce("end", () => { beep(880, 0.15); beep(587, 0.2, 0.17); });
    }
  }
}

function panel() {
  return {
    status: {
      state: "DISCONNECTED", joints: {}, temp_c: {}, voltage_v: {}, calibration: {}, versions: {},
      job: {}, rest: {}, torque: null, camera: {},
    },
    connected: false,
    statusReady: false,
    pendingCommand: null,
    log: [],
    toast: "",
    confirming: false,
    restSaveConfirming: false,
    calibConfirmArm: null, // "both" | "follower" | "leader" while the confirm box is open
    rerecordConfirming: false,
    stopConfirming: false,
    audioOn: audioEnabled,
    form: loadForm(),
    datasets: [],
    datasetsLoaded: false,
    datasetsError: false,
    datasetsRequest: 0,
    camLive: false, // a stream URL is attached to the <img>
    camError: false, // the last attach failed; a retry is pending
    retry: 0,
    statusTimer: null,
    toastTimer: null,
    cfg: null,
    T,
    PREVIEW_CHOICES,
    PREVIEW_WIDTHS,

    init() {
      this.open();
      this.loadDatasets();
      this.loadConfig();
      if (!rafStarted) {
        rafStarted = true;
        requestAnimationFrame(renderFrame);
        // Browsers only allow audio after a user gesture: create/resume the context on the first one.
        window.addEventListener("pointerdown", ensureAudio, { capture: true });
        window.addEventListener("keydown", ensureAudio, { capture: true });
      }
    },

    open() {
      // Alpine calls init() by itself; never open a second socket while one is alive.
      if (sock && sock.readyState <= WebSocket.OPEN) return;
      const proto = location.protocol === "https:" ? "wss" : "ws";
      const ws = new WebSocket(`${proto}://${location.host}/ws`);
      const mine = ++sockSeq; // handlers of an outdated socket must not touch shared state
      sock = ws;
      ws.onopen = () => {
        if (mine !== sockSeq) return;
        this.connected = true;
        this.statusTimer = setTimeout(() => ws.close(), STATUS_TIMEOUT_MS);
        ws.send("ping");
        lastPingAt = performance.now();
      };
      ws.onmessage = (ev) => {
        if (mine !== sockSeq) return;
        const now = performance.now();
        if (now - lastPingAt >= PING_MS && ws.readyState === WebSocket.OPEN) {
          ws.send("ping");
          lastPingAt = now;
        }
        let next;
        try { next = JSON.parse(ev.data); } catch (e) { return; }
        if (next?.type !== "status") return;
        clearTimeout(this.statusTimer);
        this.statusTimer = setTimeout(() => ws.close(), STATUS_TIMEOUT_MS);
        this.retry = 0;
        const status = this.status;
        const prev = status.state;
        const prevDataset = this.job().dataset;
        const prevToken = this.job().phase_token;
        const wasStale = status.worker_stale;
        if (next.seq == null || next.seq !== status.seq) {
          updateTelemetry(next.joints);
          this.status = next;
        } else {
          refreshSnapshot(status, next);
        }
        this.statusReady = true;
        if (next.worker_stale) {
          if (!wasStale) freezeClock();
        } else {
          updateClock(next.state, next.job || {});
        }
        this.syncCamera();
        if (next.worker_stale || prevToken !== this.job().phase_token) {
          this.rerecordConfirming = false;
          this.stopConfirming = false;
        }
        // Re-record is only valid while recording; close a stale confirm box.
        if (this.phase() !== "recording") this.rerecordConfirming = false;
        if (RECORD_STATES.includes(prev) && !RECORD_STATES.includes(next.state)) {
          this.rerecordConfirming = false;
          this.stopConfirming = false;
        }
        // Finalization can finish after the worker has already entered ERROR or ESTOP.
        if ((prevDataset || null) !== (this.job().dataset || null)) this.loadDatasets();
      };
      ws.onclose = () => {
        if (mine !== sockSeq) return;
        this.connected = false;
        this.statusReady = false;
        clearTimeout(this.statusTimer);
        freezeClock();
        this.closeConfirms();
        this.syncCamera();
        const delay = RECONNECT_S[Math.min(this.retry, RECONNECT_S.length - 1)];
        this.retry += 1;
        setTimeout(() => this.open(), delay * 1000);
      };
      ws.onerror = () => ws.close();
    },

    allowed(type) {
      if (ALWAYS_ALLOWED.includes(type)) return true;
      if (!this.statusReady || this.status.worker_stale || this.pendingCommand) return false;
      return (ALLOWED[this.status.state] || []).includes(type);
    },

    async post(url, body, label) {
      try {
        const r = await fetch(url, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: body === undefined ? undefined : JSON.stringify(body),
        });
        const m = await r.json();
        this.addLog(m, label);
      } catch (e) {
        this.addLog({ type: "error", cmd: label, code: "net", message: T.netError }, label);
      }
    },

    async cmd(type, args = {}) {
      if (!this.allowed(type)) return;
      if (["record_next", "record_rerecord", "record_stop"].includes(type)) {
        const token = this.job().phase_token;
        if (token) args = { ...args, expected_phase_token: token };
      }
      const requestId = Array.from(crypto.getRandomValues(new Uint8Array(16)),
        (byte) => byte.toString(16).padStart(2, "0")).join("");
      this.pendingCommand = type;
      try {
        let result;
        try {
          const response = await fetch("/api/cmd", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ type, args, v: 1, request_id: requestId }),
            signal: AbortSignal.timeout(4000),
          });
          result = await response.json();
        } catch (e) { /* The server may have accepted the command before the connection dropped. */ }
        if (result?.type !== "ack" && result?.type !== "error") {
          result = await this.waitForCommandResult(requestId);
        }
        this.addLog(result || { type: "error", code: "unknown", message: T.cmdUnknown }, type);
      } finally {
        this.pendingCommand = null;
      }
    },

    async waitForCommandResult(requestId) {
      const deadline = performance.now() + COMMAND_RESULT_WAIT_MS;
      while (performance.now() < deadline) {
        try {
          const response = await fetch(`/api/cmd/${requestId}`, { signal: AbortSignal.timeout(2000) });
          if (response.status === 404) return null;
          if (response.ok) {
            const result = await response.json();
            if (result.type === "ack" || result.type === "error") return result;
          }
        } catch (e) { /* Retry the read when the tunnel comes back. */ }
        await new Promise((resolve) => setTimeout(resolve, 500));
      }
      return null;
    },

    estop() {
      return this.post("/api/estop", undefined, "estop");
    },

    // Fast-path stop: hold in place (torque stays on) -> IDLE; also aborts PARKING. During a
    // recording it discards the episode in progress and finalizes the dataset.
    stop() {
      return this.post("/api/stop", undefined, "stop");
    },
    stopEnabled() {
      return ["TELEOP", "PARKING", ...RECORD_STATES].includes(this.status.state);
    },
    stopTitle() { return RECORD_STATES.includes(this.status.state) ? T.stopRecordingTitle : ""; },
    stopLabel() { return this.phase() === "recording" ? T.stopDiscard : T.stop; },

    addLog(m, label) {
      const id = ++logId;
      const time = new Date().toLocaleTimeString("en-GB");
      const cmd = m.cmd || label;
      if (m.type === "error") {
        const why = T.errors[m.code] ? ` — ${T.errors[m.code]}` : "";
        const text = `${T.errorPrefix}: ${cmd} (${m.code})${why} ${m.message || ""}`.trim();
        this.log.unshift({ id, kind: "error", time, text });
        this.showToast(text);
      } else {
        this.log.unshift({ id, kind: "ack", time, text: `${cmd} ${T.ok}` });
      }
      if (this.log.length > 50) this.log.pop();
    },

    showToast(text) {
      this.toast = text;
      clearTimeout(this.toastTimer);
      this.toastTimer = setTimeout(() => { this.toast = ""; }, 5000);
    },

    askDisconnect() {
      this.confirming = true;
    },
    // park=true: go to the rest pose, torque off, then disconnect; false: arm goes limp now.
    confirmDisconnect(park) {
      this.confirming = false;
      if (park) this.cmd("disconnect", { park: true });
      else this.cmd("disconnect", { park: false });
    },

    restValid() { return Boolean(this.status.rest && this.status.rest.valid); },
    parkDisconnectAllowed() {
      return this.allowed("disconnect") && this.status.state === "IDLE" && this.restValid();
    },
    parkDisconnectTitle() {
      if (!this.restValid()) return T.needRest;
      return this.status.state === "IDLE" ? T.parkTitle : T.parkOnlyIdle;
    },
    portRows() {
      const ports = this.status.ports || {};
      return ["follower", "leader"].filter((r) => r in ports).map((role) => ({
        role,
        present: ports[role],
        text: `${T.portRole[role]}: ${ports[role] ? T.portPresent : T.portMissing}`,
      }));
    },
    portsShown() {
      // Before connecting or after a failure: tells whether plugging in a cable was seen.
      return this.connected && ["DISCONNECTED", "ERROR"].includes(this.status.state) &&
        this.portRows().length > 0;
    },
    askRestSave() {
      this.restSaveConfirming = true;
    },
    confirmRestSave() {
      this.restSaveConfirming = false;
      this.cmd("rest_save");
    },
    restGo() {
      this.cmd("rest_go");
    },
    park() {
      this.cmd("park");
    },
    restText() {
      const r = this.status.rest || {};
      let what = T.restMissing;
      if (r.available && r.valid) what = r.saved_at ? `${T.restSaved} (${r.saved_at})` : T.restSaved;
      else if (r.available) what = T.restStale;
      return `${T.restPose}: ${what}`;
    },
    restClass() {
      const r = this.status.rest || {};
      return r.available && !r.valid ? "bad" : "";
    },
    torqueShown() { return typeof this.status.torque === "boolean"; },
    torqueText() {
      return `${T.torque}: ${this.status.torque ? T.torqueOn : T.torqueOff}`;
    },

    phase() { return (this.status.job && this.status.job.phase) || null; },
    phaseBanner() {
      const s = this.status.state;
      if (s === "PARKING") return T.phaseParking;
      if ((s === "TELEOP" || s === "RECORDING") && this.phase() === "approach") return T.phaseApproach;
      return ""; // recording phases are shown in the recording block
    },
    following() { return this.status.state === "TELEOP" && this.phase() === "follow"; },

    askCalibWrite(arm) {
      this.calibConfirmArm = arm;
    },
    confirmCalibWrite() {
      const arm = this.calibConfirmArm;
      this.calibConfirmArm = null;
      if (arm) this.cmd("calib_write", { arm });
    },

    // --- recording ----------------------------------------------------------------------------
    recordingActive() {
      return RECORD_STATES.includes(this.status.state) && Boolean((this.status.job || {}).dataset);
    },
    recDotShown() { return this.status.state === "RECORDING" && this.phase() === "recording"; },
    saveForm() {
      try { localStorage.setItem(FORM_KEY, JSON.stringify(this.form)); } catch (e) { /* ignore */ }
    },
    datasetExists(name) {
      return this.datasets.some((d) => d.name === name && d.root_kind === "write");
    },
    // field -> error text ("" when valid)
    formErrors() {
      const f = this.form;
      const e = {};
      const name = String(f.dataset || "");
      e.dataset = !DATASET_RE.test(name) ? T.datasetBad : this.datasetExists(name) ? T.datasetExists : "";
      const task = String(f.task || "").trim();
      e.task = task.length < 1 || task.length > 200 ? T.taskBad : "";
      for (const [k, [lo, hi]] of Object.entries(FORM_LIMITS)) {
        const v = f[k];
        const ok = typeof v === "number" && Number.isFinite(v) && v >= lo && v <= hi &&
          (k !== "episodes" || Number.isInteger(v));
        e[k] = ok ? "" : T.rangeBad(lo, hi);
      }
      return e;
    },
    formValid() { return Object.values(this.formErrors()).every((x) => !x); },
    recordStartEnabled() { return this.allowed("record_start") && this.formValid(); },
    recordStart() {
      if (!this.recordStartEnabled()) return;
      this.saveForm();
      const f = this.form;
      this.cmd("record_start", {
        dataset: f.dataset, task: String(f.task).trim(), episodes: f.episodes,
        episode_s: f.episode_s, countdown_s: f.countdown_s,
      });
    },
    job() { return this.status.job || {}; },
    // record_next: ready -> countdown; countdown -> record now; recording -> end episode early;
    // saving -> queue the next start.
    recNextEnabled() {
      const j = this.job();
      if (!this.allowed("record_next") || j.stop_requested) return false;
      const p = this.phase();
      if (p === "saving") return !j.next_queued;
      return p === "ready" || p === "countdown" || p === "recording";
    },
    recNextLabel() {
      const j = this.job();
      const fn = T.nextLabels[this.phase()];
      const n = typeof j.episode === "number" ? j.episode + 1 : T.none;
      return fn ? fn(n) : T.nextFallback;
    },
    recordNext(event) {
      if (event?.detail > 1) return;
      if (this.recNextEnabled()) return this.cmd("record_next");
    },
    rerecordEnabled() { return this.phase() === "recording" && this.allowed("record_rerecord"); },
    askRerecord() {
      if (this.rerecordEnabled()) this.rerecordConfirming = true;
    },
    confirmRerecord() {
      this.rerecordConfirming = false;
      this.cmd("record_rerecord");
    },
    stopEnabledRec() { return this.allowed("record_stop") && !this.job().stop_requested; },
    // Button: no confirm while recording (the episode is saved); Esc always asks.
    askStop(force = false) {
      if (!this.stopEnabledRec()) return;
      if (!force && this.phase() === "recording") this.recordStop();
      else this.stopConfirming = true;
    },
    recordStopLabel() {
      const j = this.job();
      if (this.phase() !== "recording" || j.min_frames_to_save == null) return T.recordStop;
      return j.frame >= j.min_frames_to_save ? T.recordStopSave : T.recordStopShort;
    },
    confirmStopText() {
      return this.phase() === "recording" && this.job().min_frames_to_save == null
        ? T.confirmStopRecording : `${this.recordStopLabel()}?`;
    },
    confirmStop() {
      this.stopConfirming = false;
      this.recordStop();
    },
    recordStop() { this.cmd("record_stop"); },
    anyConfirmOpen() {
      return this.confirming || this.restSaveConfirming || Boolean(this.calibConfirmArm) ||
        this.rerecordConfirming || this.stopConfirming;
    },
    closeConfirms() {
      this.confirming = false;
      this.restSaveConfirming = false;
      this.calibConfirmArm = null;
      this.rerecordConfirming = false;
      this.stopConfirming = false;
    },
    toggleAudio() {
      audioEnabled = !audioEnabled;
      this.audioOn = audioEnabled;
      try { localStorage.setItem(AUDIO_KEY, audioEnabled ? "on" : "off"); } catch (e) { /* ignore */ }
      ensureAudio();
      if (audioEnabled) beep(880, 0.08);
    },
    recEpisodeText() {
      const j = this.status.job || {};
      const n = typeof j.episode === "number" ? j.episode + 1 : T.none;
      return T.episodeProgress(n, j.episodes_total ?? T.none, j.episodes_saved ?? 0);
    },
    recPhaseText() { return T.recPhases[this.phase()] || this.phase() || T.none; },
    recFrameText() {
      const j = this.status.job || {};
      return `${j.frame ?? 0} ${T.frames}`;
    },

    // --- datasets ---------------------------------------------------------------------------
    async loadDatasets() {
      const request = ++this.datasetsRequest;
      try {
        const r = await fetch(DATASETS_URL);
        if (!r.ok) throw new Error(String(r.status));
        const m = await r.json();
        if (request !== this.datasetsRequest) return;
        this.datasets = Array.isArray(m.datasets) ? m.datasets : [];
        this.datasetsError = false;
      } catch (e) {
        if (request !== this.datasetsRequest) return;
        this.datasetsError = true;
      }
      this.datasetsLoaded = true;
    },
    datasetRows() {
      const datasets = this.datasets;
      return memoized(datasets, "datasetRows", () => datasets.map((d) => ({
        key: `${d.root_kind}/${d.path || d.name}`,
        name: d.name,
        path: d.path || "",
        episodes: d.episodes ?? T.none,
        frames: d.frames ?? T.none,
        fps: d.fps ?? T.none,
        cameras: (d.cameras || []).join(", ") || T.none,
        task: d.task || T.none,
        recordingState: T.datasetStates[d.recording_status] || "",
        incomplete: d.recording_status === "incomplete",
        calib: d.calibration_ok === true ? T.calibSame
          : d.calibration_ok === false ? T.calibOther : T.none,
        calibBad: d.calibration_ok === false,
        date: d.created_at ? String(d.created_at).slice(0, 16).replace("T", " ") : T.none,
        root: T.rootKinds[d.root_kind] || d.root_kind || T.none,
      })));
    },

    // --- camera preview -------------------------------------------------------------------
    previewMode() {
      const p = (this.status.camera || {}).preview;
      return PREVIEW_MODES.includes(p) ? p : "off";
    },
    cameraReachable() {
      return this.connected && !["DISCONNECTED", "CONNECTING"].includes(this.status.state);
    },
    camWanted() {
      return this.cameraReachable() && this.previewMode() !== "off" &&
        !this.status.worker_stale && !this.status.camera?.preview_stale;
    },

    // Attach/detach the MJPEG stream to match the current state; idempotent, called on every
    // status message and WS open/close. A detach always precedes the next attach, so a fresh
    // cache-busting URL is used after a WS reconnect, DISCONNECTED -> connected or off -> on.
    syncCamera() {
      if (!this.camWanted()) {
        clearTimeout(camRetryTimer);
        camRetryTimer = null;
        this.camError = false;
        this.detachCamera();
        return;
      }
      if (camSrc || camRetryTimer) return; // already streaming, or waiting to retry
      this.attachCamera();
    },
    attachCamera() {
      const img = this.$refs.cam;
      if (!img) return;
      camSrc = `${STREAM_URL}?t=${Date.now()}`;
      img.src = camSrc;
      this.camLive = true;
    },
    detachCamera() {
      const img = this.$refs.cam;
      if (img) img.removeAttribute("src"); // closes the HTTP connection
      camSrc = "";
      this.camLive = false;
    },
    onCameraLoad() {
      if (camSrc) this.camError = false;
    },
    onCameraError(ev) {
      // Ignore errors of an outdated or already-detached URL.
      if (!camSrc || !ev.target.src || !ev.target.src.endsWith(camSrc)) return;
      this.camError = true;
      this.detachCamera();
      clearTimeout(camRetryTimer);
      camRetryTimer = setTimeout(() => {
        camRetryTimer = null;
        this.syncCamera();
      }, CAM_RETRY_MS);
    },
    cameraPlaceholder() {
      if (!this.cameraReachable()) return T.camNotConnected;
      if (this.previewMode() === "off") return T.camOff;
      if (this.status.worker_stale || this.status.camera?.preview_stale) return T.camStale;
      if (this.camError) return T.camNoFrame;
      return "";
    },
    previewChoice() {
      const mode = this.previewMode();
      if (mode === "off") return "off";
      if (mode === "low") return "2";
      const fps = (this.status.camera || {}).preview_fps;
      return typeof fps === "number" ? String(Math.round(fps)) : "";
    },
    setPreview(choice) {
      if (choice.key === this.previewChoice()) return;
      const args = { mode: choice.mode };
      if (choice.fps) args.fps = choice.fps;
      this.cmd("preview_set", args);
    },
    previewWidth() {
      return (this.status.camera || {}).preview_width ?? null;
    },
    setPreviewWidth(width) {
      if (width !== this.previewWidth()) this.cmd("preview_set", { width });
    },
    cpuText() {
      const h = this.status.host || {};
      if (typeof h.cpu_agent_pct !== "number") return `${T.cpuAgent} ${T.none}`;
      const pct = (v) => typeof v === "number" ? `%${Math.round(v)}` : T.none;
      const cores = h.cpu_cores ? ` · ${h.cpu_cores} ${T.cpuCores}` : "";
      return `${T.cpuAgent} ${pct(h.cpu_agent_pct)} · ${T.cpuDevice} ${pct(h.cpu_total_pct)}${cores}`;
    },
    previewText() {
      const c = this.status.camera || {};
      const fps = typeof c.fps === "number" ? c.fps.toFixed(1) : T.none;
      const age = (value) => typeof value === "number" ? `${Math.round(value)} ms` : T.none;
      return `${T.previewLabel} ${fps} FPS · ${T.frameAge} ${age(c.age_ms)} · ` +
        `${T.previewAge} ${age(c.preview_age_ms)}`;
    },
    openSnapshot() {
      window.open(`${SNAPSHOT_URL}?t=${Date.now()}`, "_blank");
    },

    onKey(ev) {
      if (ev.repeat || ev.ctrlKey || ev.metaKey || ev.altKey) return;
      const tag = (ev.target && ev.target.tagName || "").toLowerCase();
      if (["input", "textarea", "select"].includes(tag) || (ev.target && ev.target.isContentEditable)) return;
      if (ev.code === "Space") { // EMERGENCY STOP, always
        ev.preventDefault();
        this.estop();
        return;
      }
      if (this.anyConfirmOpen()) {
        if (ev.key === "Escape") this.closeConfirms(); // Esc cancels an open confirm box
        return;
      }
      if (!this.recordingActive()) return;
      // Enter on a focused button must click that button (e.g. EMERGENCY STOP), not advance recording.
      if (ev.key === "Enter" && tag === "button") return;
      if (ev.key === "Enter" || ev.key === "ArrowRight") {
        ev.preventDefault(); // also keeps Enter from clicking a focused button
        this.recordNext();
      } else if (ev.key === "ArrowLeft") {
        ev.preventDefault();
        this.askRerecord();
      } else if (ev.key === "Escape") {
        ev.preventDefault();
        this.askStop(true);
      }
    },

    stateLabel() { return this.status.state || T.none; },
    badgeClass() { return BADGE[this.status.state] || ""; },
    hzText() { return this.status.hz == null ? `${T.none} Hz` : `${this.status.hz.toFixed(1)} Hz`; },
    fmt(v) { return jointText(v); },

    jointNames() {
      const status = this.status;
      return memoized(status, "jointNames", () => jointNames(status.joints));
    },
    barPct(arm, name) {
      const v = ((this.status.joints || {})[arm] || {})[name];
      if (typeof v !== "number") return 0;
      return jointPercent(v);
    },

    calibRows() {
      const status = this.status;
      return memoized(status, "calibRows", () => Object.entries(status.calibration || {}).map(([arm, s]) => ({
        arm,
        id: s.id || T.none,
        mark: s.match === true ? "✔" : s.match === false ? "✘" : "?",
        bad: s.match === false,
        sha: s.sha256 ? s.sha256.slice(0, 8) : T.none,
      })));
    },
    calibMismatchArms() {
      const status = this.status;
      return memoized(status, "calibMismatchArms", () => Object.entries(status.calibration || {})
        .filter(([, sample]) => sample?.match === false).map(([arm]) => arm));
    },
    calibDiffRows() {
      const status = this.status;
      return memoized(status, "calibDiffRows", () => {
        const rows = [];
        for (const arm of this.calibMismatchArms()) {
          for (const [joint, fields] of Object.entries(status.calibration[arm].diff || {})) {
            for (const [field, pair] of Object.entries(fields || {})) {
              rows.push({ key: `${arm}/${joint}/${field}`, arm, joint, field,
                file: pair?.[0] ?? T.none, motor: pair?.[1] ?? T.none });
            }
          }
        }
        return rows;
      });
    },
    // One "both" button when every arm mismatches, otherwise one button per mismatching arm.
    calibWriteTargets() {
      const status = this.status;
      return memoized(status, "calibWriteTargets", () => {
        const bad = this.calibMismatchArms();
        if (ARMS.every((a) => bad.includes(a))) return [{ arm: "both", label: T.calibWrite }];
        return bad.map((arm) => ({ arm, label: `${T.calibWrite} (${arm})` }));
      });
    },

    healthRows() {
      const status = this.status;
      const samples = status.health_samples;
      const ready = this.statusReady;
      return memoized(status, `healthRows:${ready}`, () => ARMS.map((arm) => {
        const v = status.voltage_v?.[arm];
        const temps = Object.entries(status.temp_c?.[arm] || {}).filter(([, value]) => Number.isFinite(value));
        const hottest = temps.reduce((best, entry) => !best || entry[1] > best[1] ? entry : best, null);
        const sample = samples?.[arm];
        const age = typeof sample?.age_ms === "number" ? `${(sample.age_ms / 1000).toFixed(1)} s` : "";
        const last = sample?.live === false || !ready;
        return {
          arm,
          volt: typeof v === "number" ? `${v.toFixed(1)} V` : T.none,
          hot: hottest ? `${hottest[0]} · ${hottest[1].toFixed(1)} °C` : T.none,
          age: age && last ? `${T.lastMeasurement} · ${age}` : age,
          suspect: sample?.suspect_joints?.join(", ") || "",
        };
      }), samples);
    },

    bannerShown() {
      const s = this.status;
      return s.state === "ERROR" || Boolean(s.failure_hint) || Boolean(s.message);
    },
    bannerClass() {
      return this.status.state === "ERROR" || this.status.failure_hint ? "danger" : "warn";
    },
    cameraReconnectShown() {
      const s = this.status;
      if (!this.allowed("camera_reconnect") || !s.camera?.problem) return false;
      return s.state !== "RESETTING" || this.phase() === "ready";
    },
    errorText() {
      const s = this.status;
      const hint = s.failure_hint ? (T.hints[s.failure_hint] || s.failure_hint) : "";
      return [hint, s.message].filter(Boolean).join(" — ") || s.state;
    },

    // --- device config (name, safety thresholds) ---------------------------------------------
    async loadConfig() {
      try {
        const r = await fetch("/api/config");
        if (r.ok) this.cfg = await r.json();
      } catch (e) { /* the panel works with the defaults */ }
    },
    deviceName() { return (this.cfg && this.cfg.name) || ""; },
    stateText() { return T.stateText[this.status.state] || ""; },
    tempLimits() { return (this.cfg && this.cfg.temperature_c) || SAFETY_DEFAULTS.temperature_c; },
    voltLimits(arm) {
      return ((this.cfg && this.cfg.voltage_v) || SAFETY_DEFAULTS.voltage_v)[arm] ||
        SAFETY_DEFAULTS.voltage_v[arm];
    },

    // --- schematic pose ----------------------------------------------------------------------
    pose(arm) {
      const status = this.status;
      return memoized(status, `pose:${arm}`, () => posePoints(status.joints?.[arm]));
    },
    poseShown() { return Boolean(this.pose("follower") || this.pose("leader")); },
    posePath(arm) {
      const status = this.status;
      return memoized(status, `posePath:${arm}`, () => posePath(this.pose(arm)));
    },
    poseJoint(arm, i, axis) {
      const p = this.pose(arm);
      return p ? p[i][axis].toFixed(1) : -100;
    },
    jawPath(arm) {
      const status = this.status;
      return memoized(status, `jawPath:${arm}`, () => jawPath(this.pose(arm), status.joints?.[arm]?.gripper));
    },
    // Rotation dials (pan, wrist roll): needle angle in degrees.
    dialAngle(arm, joint) {
      return dialAngle(this.status.joints?.[arm]?.[joint]);
    },
    dialShown(arm, joint) {
      return Number.isFinite(this.status.joints?.[arm]?.[joint]);
    },

    // --- joint strips: follower bar from centre, leader tick, difference ----------------------
    jointRows() {
      const status = this.status;
      return memoized(status, "jointRows", () => this.jointNames().map((name) => {
        const fv = status.joints?.follower?.[name];
        const lv = status.joints?.leader?.[name];
        const has = Number.isFinite(fv);
        const d = jointDiff(fv, lv);
        return {
          name,
          label: T.jointLabels[name] || name,
          f: this.fmt(fv),
          l: this.fmt(lv),
          d: jointDiffText(d),
          far: d !== null && Math.abs(d) >= 5,
          barLeft: has ? Math.min(50, jointPercent(fv)) : 50,
          barWidth: has ? Math.abs(jointPercent(fv) - 50) : 0,
          leaderAt: Number.isFinite(lv) ? jointPercent(lv) : null,
        };
      }));
    },

    // --- health: per-servo temperature cells and supply voltage ------------------------------
    tempCells(arm) {
      const status = this.status;
      const lim = this.tempLimits();
      return memoized(status, `tempCells:${arm}`, () => Object.entries(status.temp_c?.[arm] || {}).map(([joint, v]) => {
        const ok = Number.isFinite(v);
        const level = !ok ? "" : v >= lim.stop ? "stop" : v >= lim.warn ? "warn" : "";
        // Heat tint from 20 °C (none) to the warning threshold (full).
        const heat = ok ? Math.max(0, Math.min(1, (v - 20) / Math.max(1, lim.warn - 20))) : 0;
        return { joint, label: T.jointLabels[joint] || joint, text: ok ? v.toFixed(0) : T.none,
          level, heat: Math.round(heat * 100) };
      }), lim);
    },
    voltRow(arm) {
      const status = this.status;
      const lim = this.voltLimits(arm);
      return memoized(status, `voltRow:${arm}`, () => {
        const v = status.voltage_v?.[arm];
        const lo = lim.stop * 0.95;
        const hi = lim.warn * 1.25;
        const pct = (x) => Math.max(0, Math.min(100, ((x - lo) / (hi - lo)) * 100));
        const ok = typeof v === "number";
        return {
          text: ok ? v.toFixed(1) : T.none,
          level: !ok ? "" : v <= lim.stop ? "stop" : v <= lim.warn ? "warn" : "",
          fill: ok ? pct(v) : 0,
          warnAt: pct(lim.warn),
          stopAt: pct(lim.stop),
          scale: T.voltScale(lim.warn, lim.stop),
        };
      }, lim);
    },

    versionText() {
      const v = this.status.versions || {};
      const commit = v.lerobot_commit ? ` (${String(v.lerobot_commit).slice(0, 8)})` : "";
      return `${T.versions}: agent ${v.agent || T.none} · lerobot ${v.lerobot || T.none}${commit}`;
    },
  };
}
