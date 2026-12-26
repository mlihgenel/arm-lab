"use strict";
// Constants shared by the panel's scripts (one global scope).

// Mirror of armlab/state.py ALLOWED (+ ALWAYS_ALLOWED stop/estop).
const ALWAYS_ALLOWED = ["stop", "estop"];
const ALLOWED = {
  DISCONNECTED: ["connect", "sim_scene"],
  CONNECTING: [],
  IDLE: ["disconnect", "teleop_start", "rest_save", "rest_go", "park", "calib_write",
    "record_start", "policy_home", "policy_start", "replay_home", "replay_start", "preview_set",
    "sim_gripper", "sim_reset", "sim_joints", "sim_leader", "sim_play", "camera_reconnect"],
  TELEOP: ["record_start", "preview_set", "sim_gripper", "sim_reset", "camera_reconnect"],
  RECORDING: ["record_next", "record_rerecord", "record_stop", "preview_set"],
  RESETTING: ["record_next", "record_rerecord", "record_stop", "preview_set", "sim_reset", "camera_reconnect"],
  SAVING: ["record_next", "record_stop", "preview_set"],
  REPLAY: ["preview_set"],
  PARKING: ["sim_joints"],
  POLICY: ["preview_set"],
  ERROR: ["connect", "disconnect", "calib_write", "preview_set"],
  ESTOP: ["estop_reset", "disconnect"],
};
const BADGE = {
  IDLE: "green", TELEOP: "green", RECORDING: "blue", REPLAY: "blue", POLICY: "blue",
  SAVING: "yellow", RESETTING: "yellow", PARKING: "yellow", ERROR: "red", ESTOP: "red",
};
const ARMS = ["follower", "leader"];
const NOT_CONNECTED = ["DISCONNECTED", "CONNECTING", "ERROR"]; // states without working arms
const roughTime = (seconds) => {
  const minutes = Math.round(seconds / 60);
  if (minutes < 1) return "less than a minute";
  return minutes < 60 ? `${minutes} min` : `${Math.floor(minutes / 60)} h ${minutes % 60} min`;
};
// "2026-12-14T19:35:02" -> "2026-12-14 19:35"
const shortDate = (iso) => String(iso || "").slice(0, 16).replace("T", " ");
// Only the time when it is from today.
const recentTime = (iso) => shortDate(iso).slice(new Date(iso).toDateString() === new Date().toDateString() ? 11 : 0);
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
const MOVING_STATES = ["PARKING", "POLICY", "REPLAY"]; // the arm moves by itself
const MAIN_ACTION_WAIT_MS = 800; // after the main button changed its meaning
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
  // ``append`` must exist from the start: Alpine writes an attribute such as readonly for an
  // *undefined* value bound with a dot in it, which locked the dataset name on every fresh page.
  const form = { dataset: defaultDatasetName(), task: "", episodes: 5, episode_s: 20, countdown_s: 3,
    only_successes: false, append: false };
  try {
    const saved = JSON.parse(localStorage.getItem(FORM_KEY) || "null");
    if (saved && typeof saved === "object") {
      for (const k of Object.keys(form)) {
        if (typeof saved[k] === typeof form[k]) form[k] = saved[k];
      }
    }
  } catch (e) { /* ignore broken storage */ }
  form.append = false; // chosen on the Datasets page only, never restored
  return form;
}
