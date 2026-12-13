"use strict";
// Joint smoothing, the 2D arm drawing, the recording clock and audio cues. Non-reactive:
// one requestAnimationFrame loop writes these to the DOM.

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

// The strips' half width: body joints are degrees (+-180), the gripper 0..100.
function jointSpan(name) {
  return name === "gripper" ? 100 : 180;
}

function jointPercent(value, name) {
  return Math.max(0, Math.min(100, 50 + (value / jointSpan(name)) * 50));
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
  for (const key of ["worker_stale", "failure_hint", "message", "hz", "torque"]) {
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
    setStyle(`strip-fill-${name}`, "transform", `scaleX(${(fv ?? 0) / jointSpan(name)})`);
    setStyle(`strip-tick-${name}`, "visibility", lv === undefined ? "hidden" : "");
    if (lv !== undefined) setStyle(`strip-tick-${name}`, "transform", `translateX(${jointPercent(lv, name)}%)`);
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
