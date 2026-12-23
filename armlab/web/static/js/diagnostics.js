"use strict";
// Diagnostics uses only snapshots already received by the panel, plus the socket heartbeat.
const DIAGNOSTIC_SECONDS = 60;
const diagnosticClock = { snapshot: null, received: null, rtt: null, rttAt: null };

function diagnosticValue(value, unit = "") {
  if (!Number.isFinite(value)) return T.none;
  if (unit === "ms") {
    if (value >= 60000) return `${(value / 60000).toFixed(1)} min`;
    if (value >= 1000) return `${(value / 1000).toFixed(1)} s`;
    if (value >= 10) return `${Math.round(value)} ms`;
  }
  return `${Math.round(value * 10) / 10}${unit ? ` ${unit}` : ""}`;
}

function diagnosticAge(age, at, now) {
  return Number.isFinite(age) && at !== null ? age + Math.max(0, now - at) : null;
}

function hottestServo(status, arm) {
  const values = Object.values(status.temp_c?.[arm] || {}).filter(Number.isFinite);
  return values.length ? Math.max(...values) : null;
}

function diagnosticCameraNames(status, cfg) {
  return [...new Set([...Object.keys(cfg?.cameras || {}), ...Object.keys(status.cameras || {})])];
}

function diagnosticCamera(status, name) {
  const camera = status.cameras?.[name];
  // Only show preview measurements for the recording camera when that view is selected.
  const preview = camera?.primary && status.camera?.preview_view !== "table" ? status.camera : null;
  // The rolling FPS can stay positive for two seconds after the last viewer leaves, and
  // it can be zero during a real stall with a viewer. Prefer the actual subscription state.
  const notStreaming = preview != null && (preview.preview === "off" ||
    preview.preview_watched === false || (preview.preview_watched == null && preview.fps === 0));
  return {
    age: camera?.age_ms, previewAge: notStreaming ? null : preview?.preview_age_ms,
    fps: notStreaming ? null : preview?.fps, ready: camera?.ready, problem: camera?.problem,
    notStreaming,
  };
}

// One slot per second: time jumps and missed messages produce gaps, not fabricated samples.
class DiagnosticHistory {
  constructor() { this.clear(); }

  clear() { this.slots = Array(DIAGNOSTIC_SECONDS).fill(null); }

  prune(second) {
    for (let i = 0; i < this.slots.length; i++) {
      const slot = this.slots[i];
      if (slot && (slot.second <= second - DIAGNOSTIC_SECONDS || slot.second > second)) this.slots[i] = null;
    }
  }

  add(now, values) {
    const second = Math.floor(now / 1000);
    this.prune(second);
    const index = second % DIAGNOSTIC_SECONDS;
    if (this.slots[index]?.second !== second) this.slots[index] = { second, values: {} };
    Object.assign(this.slots[index].values, values);
  }

  window(now) {
    const second = Math.floor(now / 1000);
    this.prune(second);
    return Array.from({ length: DIAGNOSTIC_SECONDS }, (_, i) => {
      const at = second - DIAGNOSTIC_SECONDS + 1 + i;
      return at < 0 ? null : this.slots[at % DIAGNOSTIC_SECONDS]?.values || null;
    });
  }
}

function diagnosticPath(window, key) {
  const values = window.map((slot) => slot?.[key]);
  const measured = values.filter(Number.isFinite);
  if (!measured.length) return "";
  const min = Math.min(...measured), max = Math.max(...measured);
  let path = "", last = -Infinity;
  for (const [i, value] of values.entries()) {
    if (!Number.isFinite(value)) {
      if (key !== "rtt" || value !== undefined) last = -Infinity;
      continue;
    }
    // A 1.02 s heartbeat period can skip an entire wall-clock slot. Join actual RTT samples
    // across one skipped slot only when their measured times are still close together.
    const adjacent = key === "rtt"
      ? i - last <= 2 && window[i]?.rttAt - window[last]?.rttAt <= 1500
      : i - last === 1;
    const x = 1 + 118 * i / (DIAGNOSTIC_SECONDS - 1);
    const y = min === max ? 13 : 24 - 22 * (value - min) / (max - min);
    const point = `${x.toFixed(1)} ${y.toFixed(1)}`;
    path += `${adjacent ? "L" : "M"}${point}`;
    // Round-capped zero-length segment keeps isolated samples visible.
    if (!adjacent) path += `L${point}`;
    last = i;
  }
  return path;
}

const diagnosticHistory = new DiagnosticHistory();
let diagnosticOwner = null;
let lastDiagnosticRender = -Infinity;
let lastDiagnosticSample = null;

function recordDiagnosticStatus(status, now, fresh) {
  diagnosticClock.received = now;
  if (!fresh) return;
  diagnosticClock.snapshot = now;
  const second = Math.floor(now / 1000);
  if (status.worker_stale || second === lastDiagnosticSample) return;
  lastDiagnosticSample = second;
  const values = { hz: status.hz, ...status.metrics };
  for (const key of ["cpu_agent_pct", "cpu_total_pct", "temp_c", "disk_free_gb"]) values[key] = status.host?.[key];
  for (const arm of ARMS) {
    if (status.health_samples?.[arm]?.live === false) continue;
    values[`${arm}:voltage`] = status.voltage_v?.[arm];
    values[`${arm}:temperature`] = hottestServo(status, arm);
  }
  for (const name of Object.keys(status.cameras || {})) {
    const cam = diagnosticCamera(status, name);
    values[`camera:${name}:age`] = cam.age;
    values[`camera:${name}:preview`] = cam.previewAge;
    values[`camera:${name}:fps`] = cam.fps;
  }
  diagnosticHistory.add(now, values);
}

function resetDiagnosticConnection() {
  diagnosticHistory.clear();
  lastDiagnosticSample = null;
  diagnosticClock.rtt = null;
  diagnosticClock.rttAt = null;
}

function diagnosticsVisible(view) {
  return view.page === "diagnostics" && typeof document !== "undefined" && !document.hidden;
}

function renderDiagnostics(now) {
  const view = diagnosticOwner;
  if (!view || !diagnosticsVisible(view) || now - lastDiagnosticRender < 1000) return;
  lastDiagnosticRender = now;
  view.diagnosticNow = now;
  if (view.diagnosticTab === "log") {
    view.diagnosticPaths = {};
    return;
  }
  const samples = diagnosticHistory.window(now);
  const keys = new Set(samples.flatMap((slot) => Object.keys(slot || {})));
  const visible = view.diagnosticTab === "arms"
    ? ARMS.flatMap((arm) => view.diagnosticRobotRows(arm))
    : view.visibleDiagnosticSections().flatMap((section) => section.rows);
  const keysToDraw = visible.filter((row) => row.chart !== false && keys.has(row.key));
  view.diagnosticPaths = Object.fromEntries(keysToDraw.map(({ key }) => [key, diagnosticPath(samples, key)]));
}

const diagnosticsMixin = {
    diagnosticTab: null, // set by route before the page opens
    diagnosticErrors: false,
    diagnosticLog() {
      return this.diagnosticErrors ? this.log.filter((entry) => entry.kind === "error") : this.log;
    },
    diagnosticFresh() {
      const age = this.diagnosticSnapshotAge();
      return this.connected && this.statusReady && !this.status.worker_stale && !this.status.transitioning &&
        age !== null && age <= STATUS_TIMEOUT_MS;
    },
    diagnosticArmsLive() {
      return this.diagnosticFresh() && Boolean(BADGE[this.status.state]) && !NOT_CONNECTED.includes(this.status.state) &&
        !ARMS.some((arm) => this.status.health_samples?.[arm]?.live === false);
    },
    diagnosticIssueTab() {
      const s = this.status;
      if (s.failure_hint === "save_failed") return "computer";
      if (["link_lost", "sim_lost"].includes(s.failure_hint) || s.worker_stale) return "connection";
      if (s.failure_hint) return "arms";
      if (s.camera?.problem || Object.values(s.cameras || {}).some((c) => c.problem)) return "cameras";
      return "arms";
    },
    diagnosticSummary() {
      const s = this.status, d = T.diagnostics;
      const single = (level, text, tab) => ({ level, items: [{ text, tab }] });
      if (!this.diagnosticFresh()) return single("unknown", d.unknown, "connection");
      const danger = [], warn = [];
      const hint = s.failure_hint;
      if (hint || s.state === "ERROR" || s.state === "ESTOP") {
        const fallback = s.state === "ESTOP" ? T.estopActive : d.error;
        danger.push({ text: (hint === "sim_lost" || (s.sim && hint === "port_swap") ? s.message : null) || T.hints[hint] || s.message || fallback, tab: this.diagnosticIssueTab() });
      }
      const disconnected = NOT_CONNECTED.includes(s.state);
      if (!disconnected || danger.length) {
        const cameras = Object.entries(s.cameras || {});
        if (s.camera?.problem && !cameras.some(([, cam]) => cam.primary || cam.problem)) {
          danger.push({ text: d.noFrames, tab: "cameras" });
        }
        for (const [name, cam] of cameras) {
          if (cam.problem || (cam.primary && s.camera?.problem)) {
            danger.push({ text: d.cameraProblem(name), tab: "cameras" });
          } else if (cam.ready === false && !disconnected) {
            warn.push({ text: d.cameraWaiting(name), tab: "cameras" });
          }
        }
        for (const arm of ARMS) {
          if (s.calibration?.[arm]?.match === false && hint !== "calib_mismatch") {
            danger.push({ text: d.mismatch(arm), tab: "arms" });
          }
          if (s.health_samples?.[arm]?.live === false) continue;
          const voltage = this.voltRow(arm);
          if (voltage.level && hint !== "undervolt") {
            (voltage.level === "stop" ? danger : warn).push({ text: d.low(arm, voltage.text), tab: "arms" });
          }
          const hot = this.tempCells(arm).filter((cell) => cell.level);
          const cell = hot.find((c) => c.level === "stop") || hot[0];
          if (cell && hint !== "overtemp") {
            (cell.level === "stop" ? danger : warn).push({ text: d.hot(arm, cell.label, cell.text), tab: "arms" });
          }
        }
      }
      if (this.doctorReport?.failed || this.doctorReport?.warnings) {
        const when = this.doctorCheckedAt ? " · " + T.doctor.checked(this.doctorCheckedAt) : "";
        warn.push({ text: T.doctor.title + " · " + T.doctor.summary(this.doctorReport) + when, tab: "computer" });
      }
      if (danger.length || warn.length) {
        return { level: danger.length ? "danger" : "warn", items: [...danger, ...warn] };
      }
      if (disconnected) return single("unknown", d.connect, "arms");
      if (!this.diagnosticArmsLive()) return single("unknown", d.unknown, "arms");
      return single("ok", d.fine, "arms");
    },
    visibleDiagnosticSections() {
      if (this.diagnosticTab === "arms" || this.diagnosticTab === "log") return [];
      const sections = this.diagnosticSections();
      return this.diagnosticTab ? sections.filter((section) => section.tab === this.diagnosticTab) : sections;
    },
    diagnosticNow: 0,
    diagnosticPaths: {},
    diagnosticSnapshotAge() {
      return diagnosticAge(0, diagnosticClock.snapshot, this.diagnosticNow);
    },
    diagnosticSnapshotText() {
      const age = this.diagnosticSnapshotAge();
      return age === null ? T.diagnostics.unknown : T.diagnostics.snapshotAge(diagnosticValue(age, "ms"));
    },
    diagnosticHealthAge(arm) {
      const sample = this.status.health_samples?.[arm];
      const age = diagnosticAge(sample?.age_ms, diagnosticClock.received, this.diagnosticNow);
      return T.diagnostics.sampleAge(diagnosticValue(age, "ms"), sample?.live === false || !this.statusReady);
    },
    diagnosticPort(arm) {
      const cfg = arm === "follower" ? this.cfg?.robot : this.cfg?.teleop;
      if (this.virtualPort(arm)) return `${cfg?.port || T.none} · ${T.virtualPort}`;
      const present = this.status.ports?.[arm];
      const state = present === true ? T.portPresent : present === false ? T.portMissing : T.none;
      return `${cfg?.port || T.none} · ${state}`;
    },
    diagnosticRobotRows(arm) {
      return [
        { key: `${arm}:voltage`, label: T.diagnostics.voltage, value: diagnosticValue(this.status.voltage_v?.[arm], "V") },
        { key: `${arm}:temperature`, label: T.hottest, value: diagnosticValue(hottestServo(this.status, arm), "°C") },
      ];
    },
    diagnosticSections() {
      const s = this.status;
      const d = T.diagnostics;
      const host = s.host || {};
      const row = (key, label, value, unit) => ({ key, label, value: diagnosticValue(value, unit) });
      const age = (value) => diagnosticAge(value, diagnosticClock.snapshot, this.diagnosticNow);
      const metrics = (specs) => specs.map(([key, label, unit]) => row(key, label, s.metrics?.[key], unit));
      const cameras = diagnosticCameraNames(s, this.cfg).flatMap((name) => {
        const cam = diagnosticCamera(s, name);
        const config = this.cfg?.cameras?.[name];
        const prefix = `camera:${name}:`;
        const captureAge = age(cam.age);
        const previewValue = (key, label, value, unit) => cam.notStreaming
          ? { key, label, value: d.notStreaming, chart: false }
          : row(key, label, value, unit);
        return [
          { ...row(`${prefix}age`, `${name} · ${T.frameAge}`, captureAge, "ms"),
            level: cam.problem ? "danger" : captureAge > 500 ? "warn" : "" },
          previewValue(`${prefix}preview`, `${name} · ${T.previewAge}`, age(cam.previewAge), "ms"),
          previewValue(`${prefix}fps`, `${name} · ${d.previewFps}`, cam.fps, "fps"),
          { key: `${prefix}ready`, label: `${name} · ${d.ready}`,
            value: cam.ready === true ? d.yes : cam.ready === false ? d.no : T.none,
            level: cam.ready === false ? (cam.problem ? "danger" : "warn") : "" },
          { key: `${prefix}configured`, label: `${name} · ${d.configuredFps}`, value: diagnosticValue(config?.fps, "fps") },
        ];
      });
      const rttAge = diagnosticAge(0, diagnosticClock.rttAt, this.diagnosticNow);
      const rtt = rttAge === null || rttAge > 3000 ? null : diagnosticClock.rtt;
      return [
        { key: "control", tab: "loop", title: T.loop, rows: [
          row("hz", d.loopRate, s.hz, "Hz"), ...metrics(T.metrics),
        ] },
        { key: "cameras", tab: "cameras", title: T.camList, rows: [...cameras, ...metrics(T.cameraMetrics)] },
        { key: "system", tab: "computer", title: d.system, detail: this.machineName() || T.none, rows: [
          row("cpu_agent_pct", T.cpuAgent, host.cpu_agent_pct, "%"),
          { key: "cpu_total_pct", label: d.cpuTotal, value: Number.isFinite(host.cpu_total_pct)
            ? diagnosticValue(host.cpu_total_pct, "%") : d.linuxOnly },
          row("cpu_cores", T.cpuCores, host.cpu_cores, ""),
          row("temp_c", d.hostTemperature, host.temp_c, "°C"),
          row("disk_free_gb", d.diskFree, host.disk_free_gb, "GB"),
        ] },
        { key: "connection", tab: "connection", title: d.connection, rows: [
          { key: "ws", label: d.websocket, value: this.connected ? T.connected : T.disconnected },
          row("rtt", d.rtt, rtt, "ms"),
          row("rttAge", d.rttAge, rttAge, "ms"),
          row("messageAge", d.messageAge, diagnosticAge(0, diagnosticClock.received, this.diagnosticNow), "ms"),
          row("clients", T.clients, s.clients, ""),
        ] },
      ];
    },
};
