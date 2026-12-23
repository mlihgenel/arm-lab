"use strict";
// Pages are chosen by the URL hash (#/record, #/datasets/id:<id>), so the server needs no routes
// and the one WebSocket stays open while the user moves around. Changing pages sends no command.

const PAGES = ["setup", "control", "simulation", "record", "datasets", "training", "run", "activity", "diagnostics", "settings"];
const CAMERA_PAGES = ["control", "simulation", "record", "run"];

function parseHash(hash) {
  const match = /^#\/([a-z]+)(?:\/(.*))?$/.exec(hash || "");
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
  if (/^#\/health(\/|$)/.test(hash || "")) return "#/diagnostics";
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
    // The real arm is driven on Control, the simulated one on Simulation. The other page of the
    // two only offers the switch. The cards are shared, so they exist once in the document.
    driving() { return this.page === (this.isSimMode() ? "simulation" : "control"); },
    cameraShown() {
      return CAMERA_PAGES.includes(this.page) &&
        (!["control", "simulation"].includes(this.page) || this.driving());
    },
    // In simulation the picture shows the arm, with the gripper turned as it is.
    armShown() { return this.cameraShown() && this.page !== "simulation" && !(this.page === "record" && this.isSimMode()); },
    route() {
      const moved = movedHash(location.hash);
      if (moved) history.replaceState(null, "", moved); // Back does not lead into the old address again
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
      const changed = page !== this.page;
      this.page = page;
      diagnosticOwner = page === "diagnostics" ? this : null;
      if (page === "diagnostics") {
        const tab = Object.keys(T.diagnostics.tabs).includes(item) ? item : "arms";
        if (changed || tab !== this.diagnosticTab) {
          this.calibConfirmArm = null;
          this.diagnosticTab = tab;
          this.diagnosticPaths = {};
          if (tab === "computer") this.loadDoctor();
        }
      }
      if (page === "settings") {
        const tab = SETTINGS_TABS.includes(item) ? item : "general";
        if (changed || tab !== this.settingsTab) {
          this.settingsTab = tab;
          this.settingsPicker = null;
          this.settingsLimitAsk = null;
          this.trashEmptyAsk = null;
          this.hubAsk = null;
          this.settingsNotice = "";
        }
        if (changed || !this.settingsData) this.loadSettings();
        if (tab === "hub") this.loadHub();
      } else {
        this.settingsPicker = null;
      }
      this.viewMoved = !changed;
      this.routeDataset(page === "datasets" ? item : null, page === "datasets" && !changed);
      this.routeTraining(page === "training" ? item : null, changed);
      this.routeRun(page === "run" ? item : null);
      if (!changed) return;
      this.recordResult = null;
      this.recordEnds += 1;
      this.closeConfirms();
      if (page === "datasets") {
        this.loadDatasets();
        this.loadTargets();
      }
      if (page === "training") this.loadDatasets(); // to choose one to train with
      if (page === "activity") this.loadJobs();
      if (page === "run") this.loadRun();
      if (this.trainingShown()) this.loadTraining();
      this.syncCamera(); // no stream on pages without the camera
    },
    // Tab title: the page, the device and its computer, and a red dot while a session records, so it shows from another tab.
    tabTitle() {
      const recording = RECORD_STATES.includes(this.status?.state);
      const where = this.deviceName() ? ` \u00b7 ${this.deviceName()}${this.machineName() ? ` @ ${this.machineName()}` : ""}` : "";
      return `${recording ? "\u25cf REC \u00b7 " : ""}${T.pages[this.page] || T.pages.control}${where} \u00b7 ${T.title}`;
    },
    // Opening the panel while a recording session, a model or a replay runs goes to it.
    followRecording(state) {
      if (this.routed) return;
      this.routed = true;
      if (RECORD_STATES.includes(state)) {
        if (this.page !== "record") location.hash = "#/record";
      } else if (state === "POLICY") {
        if (this.page !== "run") location.hash = "#/run";
      } else if (state === "REPLAY") {
        if (!this.driving()) location.hash = this.drivingHash();
      } else if (this.page === "control" && this.isSimMode()) {
        location.hash = "#/simulation";
      }
    },
    // The tab of a dataset is not in the address: every dataset opens with its overview.
    routeDataset(item, here) {
      if (item === "add" || item === "merge") {
        this.selected = null;
        this.datasetBack = null;
        this.datasetTab = "overview";
        this.upload = null;
        this.dropDatasetDrafts();
        if (here) globalThis.scrollTo?.(0, 0);
        if (item === "merge") {
          this.leaveDatasetAdd();
          this.enterDatasetMerge();
        } else {
          this.leaveDatasetMerge();
          this.enterDatasetAdd();
        }
        return;
      }
      this.leaveDatasetAdd();
      this.leaveDatasetMerge();
      const open = this.selected?.startsWith("id:") ? this.selected.slice(3) : null;
      this.datasetBack = here && !item ? open || this.datasetBack : null;
      this.selected = item;
      this.datasetTab = "overview";
      this.upload = null;
      this.dropDatasetDrafts();
      if (here && item) globalThis.scrollTo?.(0, 0); // the list may have been far down
      this.pinDataset();
    },
    openDataset(id) { location.hash = `#/datasets/id:${id}`; },
    closeDataset() { location.hash = "#/datasets"; },
    // Resolve old name-only bookmarks once. Never pick the first of several matches.
    pinDataset() {
      if (!this.selected || this.selected.startsWith("id:") || !this.datasetsLoaded) return;
      const matches = this.datasets.filter((d) => d.name === this.selected);
      if (matches.length === 1) this.openDataset(matches[0].dataset_id);
      else if (!matches.length) this.datasetGone();
      else this.closeDataset();
    },
    selectedDataset() {
      return this.selected ? this.datasetRows().find((d) => "id:" + d.id === this.selected) || null : null;
    },
    // What a recording needs. ``fix`` is the button that solves it; ``waits``: not known before Connect.
    preflight() {
      const calib = Object.values(this.status.calibration || {});
      const camera = this.status.camera || {};
      const connected = !NOT_CONNECTED.includes(this.status.state);
      // Every camera must deliver frames: a silent second camera is named, not hidden.
      // `ready` is the agent's own decision (a fresh frame for a recording observation), so the
      // checklist and the record command can never disagree.
      const silent = Object.entries(this.status.cameras || {})
        .filter(([, c]) => c.problem || c.ready === false).map(([key]) => key);
      // Names only: Alpine calls any function that a template expression gives.
      const command = (type, label) => ({ label, command: type, enabled: this.allowed(type) });
      const link = (href, label) => ({ label, href, enabled: true });
      const checks = [
        ...(this.status.state === "ESTOP"
          ? [{ key: "estop", label: T.checkEstop, ok: false, fix: command("estop_reset", T.unlock) }] : []),
        { key: "arms", label: T.checkArms, ok: connected,
          fix: this.status.state === "CONNECTING" ? null : command("connect", T.connect) },
        { key: "calibration", label: T.checkCalib, ok: calib.length > 0 && calib.every((c) => c.match === true),
          waits: !connected && !calib.some((c) => c.match === false),
          fix: link("#/diagnostics/arms", T.openDiagnostics) },
        {
          key: "camera",
          label: silent.length ? T.checkCameraNamed(silent) : T.checkCamera,
          ok: this.cameraReachable() && !camera.problem && !silent.length,
          waits: !connected && !camera.problem,
          fix: this.cameraReconnectShown() ? command("camera_reconnect", T.cameraReconnect) : null,
          hint: this.status.sim || this.cfg?.sim ? "" : T.checkCable,
        },
        { ...this.diskCheck(), fix: link("#/datasets", T.openDatasets) },
        { key: "rest", label: T.checkRest, ok: this.restValid(), optional: true, waits: !connected,
          fix: command("rest_save", T.restSave) },
      ];
      return checks.map((c) => {
        const waits = !c.ok && Boolean(c.waits);
        return { ...c, waits, fix: c.ok || waits ? null : c.fix, hint: c.ok || waits || c.fix ? "" : c.hint || "" };
      });
    },
    runFix(check, event) {
      if (event?.detail > 1) return; // the second click of a double click
      if (!check.fix?.command || !check.fix.enabled) return;
      if (check.fix.command === "rest_save") this.askRestSave(); // asks first
      else this.cmd(check.fix.command);
    },
    preflightReady() {
      if (this.recordingUnavailable() || !this.statusReady || this.status.worker_stale || this.status.transitioning) return false;
      return this.preflight().every((c) => c.optional || (c.ok && !this.recordError("record_start", c.key)));
    },
    checksShown() { return this.checksOpen || !this.preflightReady(); },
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
      if (c.sim) rows.push([T.cfgKind, T.simulation]);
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
