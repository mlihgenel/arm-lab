"use strict";
// Pages are chosen by the URL hash (#/record, #/datasets/id:<id>), so the server needs no routes
// and the one WebSocket stays open while the user moves around. Changing pages sends no command.

const PAGES = ["setup", "control", "record", "datasets", "training", "activity", "diagnostics", "settings"];
const CAMERA_PAGES = ["control", "record"];

function parseHash(hash) {
  const match = /^#\/([a-z]+)(?:\/(.*))?$/.exec(hash || "");
  if (match?.[1] === "health") return { page: "diagnostics", item: null };
  if (!match || !PAGES.includes(match[1])) return { page: "control", item: null };
  let item = null;
  try { item = match[2] ? decodeURIComponent(match[2]) : null; } catch (e) { /* bad escape */ }
  return { page: match[1], item };
}

// Where the pages of older versions went: bookmarks and open tabs still have their addresses.
function movedHash(hash) {
  const model = /^#\/models\/(.+)$/.exec(hash || "");
  if (model) return `#/training/model/${model[1]}`;
  if (/^#\/models\/?$/.test(hash || "")) return "#/training/models";
  return /^#\/jobs(\/|$)/.test(hash || "") ? "#/activity" : "";
}

// The views of the Training page: runs, models, run/<id>, model/<id>, new and new/<kind>/<id>.
function trainingView(item) {
  const [view, first, second] = (item || "").split("/");
  if (view === "models") return { view };
  if (["run", "model"].includes(view) && first) return { view, id: first };
  if (view !== "new") return { view: "runs" };
  return TRAIN_KINDS.includes(first) && second ? { view, kind: first, id: second } : { view };
}

const routerMixin = {
    route() {
      const moved = movedHash(location.hash);
      if (moved) location.hash = moved;
      const { page, item } = parseHash(location.hash);
      // The setup modal keeps the current page behind it. Its hash cannot dismiss it.
      if (this.setupMode()) {
        if (page !== "setup") location.hash = "#/setup";
        return;
      }
      if (page === "setup") {
        if (this.cfg || this.statusReady) location.hash = "#/control";
        return;
      }
      if (page === "diagnostics" && location.hash.startsWith("#/health")) location.hash = "#/diagnostics";
      const changed = page !== this.page;
      this.page = page;
      diagnosticOwner = page === "diagnostics" ? this : null;
      this.selected = page === "datasets" ? item : null;
      this.upload = null;
      this.deleteConfirm = null;
      this.episodesToDelete = "";
      this.pinDataset();
      this.routeTraining(page === "training" ? item : null, changed);
      if (!changed) return;
      this.closeConfirms();
      if (page === "datasets") {
        this.loadDatasets();
        this.loadTargets();
      }
      if (page === "settings") {
        this.loadDoctor();
      }
      if (page === "training") this.loadDatasets(); // to choose one to train with
      if (page === "activity") this.loadJobs();
      if (this.trainingShown()) this.loadTraining();
      this.syncCamera(); // no stream on pages without the camera
    },
    // Tab title: the page, the device and its computer, and a red dot while a session records, so it shows from another tab.
    tabTitle() {
      const recording = RECORD_STATES.includes(this.status?.state);
      const where = this.deviceName() ? ` \u00b7 ${this.deviceName()}${this.machineName() ? ` @ ${this.machineName()}` : ""}` : "";
      return `${recording ? "\u25cf REC \u00b7 " : ""}${T.pages[this.page] || T.pages.control}${where} \u00b7 ${T.title}`;
    },
    // Opening the panel while a recording session runs goes to it.
    followRecording(state) {
      if (this.routed) return;
      this.routed = true;
      if (RECORD_STATES.includes(state) && this.page !== "record") location.hash = "#/record";
    },
    openDataset(id, opener = null) {
      if (opener && this.selected !== `id:${id}`) this.drawerOpener = opener;
      location.hash = `#/datasets/id:${id}`;
    },
    closeDataset() { location.hash = "#/datasets"; },
    // Resolve old name-only bookmarks once. Never pick the first of several matches.
    pinDataset() {
      if (!this.selected || this.selected.startsWith("id:") || !this.datasetsLoaded) return;
      const matches = this.datasets.filter((d) => d.name === this.selected);
      if (matches.length === 1) this.openDataset(matches[0].dataset_id);
      else this.closeDataset();
    },
    selectedDataset() {
      return this.selected ? this.datasetRows().find((d) => "id:" + d.id === this.selected) || null : null;
    },
    // 01 connect .. 05 train: where the user is in the workflow.
    flowSteps() {
      const state = this.status.state;
      const connected = !NOT_CONNECTED.includes(state);
      const recording = RECORD_STATES.includes(state);
      const current = !connected ? 0 : recording ? 2 : 1;
      return T.flow.map((label, i) => ({
        number: String(i + 1).padStart(2, "0"),
        label,
        state: i < current ? "done" : i === current ? "current" : "todo",
        href: i >= 3 ? "#/datasets" : i === 2 ? "#/record" : "#/control",
      }));
    },
    preflight() {
      const calib = Object.values(this.status.calibration || {});
      const camera = this.status.camera || {};
      // Every camera must deliver frames: a silent second camera is named, not hidden.
      // `ready` is the agent's own decision (a fresh frame for a recording observation), so the
      // checklist and the record command can never disagree.
      const silent = Object.entries(this.status.cameras || {})
        .filter(([, c]) => c.problem || c.ready === false).map(([key]) => key);
      return [
        { key: "arms", label: T.checkArms, ok: !NOT_CONNECTED.includes(this.status.state) },
        { key: "calibration", label: T.checkCalib, ok: calib.length > 0 && calib.every((c) => c.match === true) },
        {
          key: "camera",
          label: silent.length ? T.checkCameraNamed(silent) : T.checkCamera,
          ok: this.cameraReachable() && !camera.problem && !silent.length,
        },
        { key: "rest", label: T.checkRest, ok: this.restValid(), optional: true },
        this.diskCheck(),
      ];
    },
    // Room for the temporary frames of an episode this long (the agent applies the same rule).
    diskCheck() {
      const free = (this.status.host || {}).disk_free_gb;
      const cameras = Object.values((this.cfg || {}).cameras || {});
      const fps = ((this.cfg || {}).loop || {}).record_hz;
      if (typeof free !== "number" || !cameras.length || !fps) {
        return { key: "disk", label: T.checkDisk(typeof free === "number" ? free : null), ok: true };
      }
      const bytes = cameras.reduce((n, c) => n + c.width * c.height * 3, 0) * fps *
        (Number(this.form.episode_s) || 0) * 1.05;
      const wanted = (2 * bytes + 2 ** 30) / 1e9;
      return { key: "disk", label: T.checkDisk(free, wanted), ok: free >= wanted };
    },
    configRows() {
      const c = this.cfg || {};
      const rows = [[T.cfgDevice, c.name]];
      if (c.host) rows.push([T.machine, c.host]);
      if (c.mock) rows.push([T.cfgKind, T.cfgMock]);
      for (const arm of ARMS) {
        const side = arm === "follower" ? c.robot : c.teleop;
        if (side) rows.push([arm, [side.id, side.port].filter(Boolean).join(" · ")]);
      }
      for (const [name, cam] of Object.entries(c.cameras || {})) {
        rows.push([`${T.camera} ${name}`, `${cam.path} · ${cam.width}×${cam.height} · ${cam.fps} fps`]);
      }
      if (c.loop) rows.push([T.cfgLoop, `teleop ${c.loop.teleop_hz} Hz · record ${c.loop.record_hz} Hz`]);
      if (c.estop_mode) rows.push([T.cfgEstop, c.estop_mode]);
      return rows.map(([label, value]) => ({ label, value: value || T.none }));
    },
};
