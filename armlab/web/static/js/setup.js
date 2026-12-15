"use strict";
// Setup mode: the first-run wizard (Ports → Cameras → Calibration → Save). The agent runs with no
// arm; this page only lists USB ports (the user pulls a cable, the list changes), previews a
// camera when asked, and writes the device file. Nothing here moves an arm.

const SETUP_STEPS = ["ports", "cameras", "calibration", "save"];
const CAL_JOINTS = ["shoulder_pan", "shoulder_lift", "elbow_flex", "wrist_flex", "wrist_roll", "gripper"];
// What the calibration 3D box draws: the middle pose (all zero) before homing, then the arm live.
// Read by the 3D view every frame, so it lives outside Alpine's reactive proxy.
let calPose = { follower: Object.create(null), leader: Object.create(null) };
let calPoll = null;

// A camera typed by hand (the Advanced part). Found cameras come ready from the agent.
function blankCamera(index) {
  return {
    auto: false, name: index === 0 ? "front" : `camera${index + 1}`, path: "", width: 640, height: 480, fps: 30,
    image: "", facts: null, error: "", busy: false,
  };
}

const setupMixin = {
    setup: {
      step: "ports", ports: [], roles: {}, pending: null, removed: {}, error: "", busy: false,
      cameras: { found: [], listed: false, hint: "" }, drafts: [], finding: false, findDone: false, findErrors: [],
      calib: { dir: "", follower: [], leader: [] }, followerId: "", leaderId: "",
      check: { follower: null, leader: null }, checking: { follower: false, leader: false },
      checkError: { follower: "", leader: "" }, extraDir: "", extraError: "",
      cal: { role: null, status: null, busy: false, error: "", held: false, id: "", overwrite: false },
      writing: { follower: false, leader: false }, writeAsk: null,
      name: "so101", saved: null, devices: [], mode: "new", updateName: "",
    },

    setupMode() { return Boolean(this.cfg && this.cfg.setup); },

    // Always POST/GET with the tab credential. A POST needs the operator tab: take control first.
    async setupApi(method, path, body, timeoutMs = 20000) {
      if (method === "POST" && !this.operator) await this.changeControl("take");
      try {
        const r = await panelFetch(path, {
          method,
          headers: body === undefined ? {} : { "Content-Type": "application/json" },
          body: body === undefined ? undefined : JSON.stringify(body),
          signal: AbortSignal.timeout(timeoutMs),
        });
        let data = null;
        try { data = await r.json(); } catch (e) { /* not JSON */ }
        if (r.ok && data && data.ok) return data;
        return { ok: false, error: (data && data.error) || `HTTP ${r.status}` };
      } catch (e) { return { ok: false, error: T.netError }; }
    },

    // Called once the device config says this agent is in setup mode.
    async enterSetup() {
      if (this.page !== "setup") location.hash = "#/setup";
      await this.setupRefreshPorts();
      this.setupLoadCameras();
      this.setupLoadCalibration();
    },

    setupStepNo() { return SETUP_STEPS.indexOf(this.setup.step); },
    setupGo(step) {
      this.setup.error = "";
      this.setup.step = step;
      if (step === "save") this.setupLoadDevices();
    },
    // Device files of this computer. The one already using these arms is offered for update, so
    // its other settings (dataset folders, loop rates, camera fourcc) are kept.
    async setupLoadDevices() {
      const r = await this.setupApi("GET", "/api/setup/devices");
      if (!r.ok) return;
      const s = this.setup;
      s.devices = r.devices.filter((d) => d.valid);
      const same = s.devices.find((d) => d.same_arms);
      if (!s.updateName) s.updateName = (same || s.devices.find((d) => d.name === r.default) || s.devices[0] || {}).name || "";
      if (same && s.mode === "new" && !s.saved) s.mode = "update";
    },

    setupApply(data) {
      this.setup.ports = data.ports || [];
      this.setup.roles = data.roles || {};
      this.setup.pending = data.pending || null;
      this.setup.removed = data.removed || {};
    },

    async setupRefreshPorts() {
      const r = await this.setupApi("GET", "/api/setup/ports");
      if (r.ok) this.setupApply(r);
      else this.setup.error = r.error;
    },

    // role: follower|leader. step: start, removed, returned (one USB cable out, then back in).
    async setupIdentify(role, step) {
      this.setup.busy = true;
      this.setup.error = "";
      const r = await this.setupApi("POST", "/api/setup/ports/identify", { role, step });
      this.setup.busy = false;
      if (r.ok) this.setupApply(r);
      else this.setup.error = r.error;
    },
    async setupResetPorts() {
      const r = await this.setupApi("POST", "/api/setup/ports/reset");
      this.setup.error = r.ok ? "" : r.error;
      if (r.ok) this.setupApply(r);
    },
    // What the page tells the user to do next for a role.
    setupPortPrompt(role) {
      const s = this.setup;
      if (s.roles[role]) return "";
      if (s.pending === role && s.removed[role]) return T.setup.plugBack(role);
      if (s.pending === role) return T.setup.pullCable(role);
      return T.setup.notFound;
    },
    setupPortsDone() { return Boolean(this.setup.roles.follower && this.setup.roles.leader); },
    setupPortLabel(p) {
      return p ? p.device + (p.serial ? ` · ${p.serial}` : "") : "—";
    },

    async setupLoadCameras() {
      const r = await this.setupApi("GET", "/api/setup/cameras");
      if (!r.ok) return;
      this.setup.cameras = r;
    },
    // Open every camera and measure what it really gives; the user does not type a size or a rate.
    async setupFindCameras() {
      const s = this.setup;
      s.finding = true;
      s.error = "";
      const r = await this.setupApi("POST", "/api/setup/cameras/find", undefined, 300000);
      s.finding = false;
      if (!r.ok) { s.error = r.error; return; }
      const found = r.found.map((c) => ({
        auto: true, name: c.name, path: c.path, width: c.width, height: c.height, fps: c.fps, fourcc: c.fourcc || null,
        label: c.label || "", lerobot: c.lerobot || { ok: null, error: null },
        image: c.image, facts: { width: c.width, height: c.height, fps: c.fps, fourcc: c.fourcc || null, measured: true },
        error: "", busy: false,
      }));
      s.drafts = [...found, ...s.drafts.filter((d) => !d.auto)];
      s.findErrors = r.errors || [];
      s.findDone = true;
    },
    setupAddCamera() {
      if (this.setup.drafts.length < (this.setup.cameras.max || 6)) {
        this.setup.drafts.push(blankCamera(this.setup.drafts.length));
      }
    },
    setupRemoveCamera(i) { this.setup.drafts.splice(i, 1); },
    async setupPreview(i) {
      const d = this.setup.drafts[i];
      d.busy = true;
      d.error = "";
      const r = await this.setupApi("POST", "/api/setup/camera/preview", {
        name: d.name, path: String(d.path).trim(), width: Number(d.width), height: Number(d.height), fps: Number(d.fps),
      });
      d.busy = false;
      if (!r.ok) { d.error = r.error; d.image = ""; d.facts = null; return; }
      d.image = r.image;
      d.facts = { width: r.width, height: r.height, fps: r.fps, requested: r.requested };
    },
    setupCameraFacts(d) {
      if (!d.facts) return "";
      return d.facts.measured
        ? T.setup.measuredFacts(d.facts.width, d.facts.height, d.facts.fps) + (d.facts.fourcc ? ` · ${d.facts.fourcc}` : "")
        : T.setup.cameraFacts(d.facts.width, d.facts.height, d.facts.fps);
    },
    // What LeRobot said when it opened the camera in this mode, as a recording will.
    setupLerobotText(d) {
      const l = d.lerobot;
      if (!d.auto || !l) return "";
      if (l.ok === true) return T.setup.lerobotOk;
      if (l.ok === false) return T.setup.lerobotFailed(l.error || "");
      return l.error || T.setup.lerobotUnchecked;
    },
    setupCameraRefused() {
      return this.setup.drafts.some((d) => String(d.path).trim() && d.lerobot && d.lerobot.ok === false);
    },
    // A hand-typed mode the camera did not deliver: the page says so, and what to use instead.
    setupCameraMismatch(d) {
      const f = d.facts;
      if (!f || f.measured || !f.requested) return "";
      const r = f.requested;
      const sizeOff = f.width !== r.width || f.height !== r.height;
      const fpsOff = f.fps !== null && f.fps < 0.8 * r.fps;
      return sizeOff || fpsOff ? T.setup.mismatch(r.width, r.height, r.fps, f.width, f.height, f.fps) : "";
    },

    async setupLoadCalibration() {
      const r = await this.setupApi("GET", "/api/setup/calibration");
      if (!r.ok) return;
      this.setup.calib = r;
      if (!this.setup.followerId) this.setup.followerId = r.follower[0] || "follower_arm";
      if (!this.setup.leaderId) this.setup.leaderId = r.leader[0] || "leader_arm";
    },
    // Read the arm's calibration from its motors (read only) and pick the file that holds the same
    // values: the one Connect will accept. No guessing by name or date.
    async setupCheckCalibration(role) {
      const s = this.setup;
      s.checking[role] = true;
      s.checkError[role] = "";
      const r = await this.setupApi("POST", "/api/setup/calibration/check", { role }, 120000);
      s.checking[role] = false;
      if (!r.ok) { s.checkError[role] = r.error; s.check[role] = null; return; }
      s.check[role] = r;
      if (r.matches.length === 1) {
        if (role === "follower") s.followerId = r.matches[0];
        else s.leaderId = r.matches[0];
      }
    },
    // Where a calibration file was found, when that is not LeRobot's own current folder.
    setupFileWhere(f) {
      const parts = [];
      if (f.legacy) parts.push(T.setup.whereLegacy);
      if (f.source && f.source !== "lerobot") parts.push(f.source === "added" ? T.setup.whereAdded : f.source);
      if (f.match && !f.in_place) parts.push(T.setup.willCopy);
      return parts.join(" · ");
    },
    async setupAddCalibrationDir() {
      const s = this.setup;
      s.extraError = "";
      const r = await this.setupApi("POST", "/api/setup/calibration/dirs", { path: s.extraDir });
      if (!r.ok) { s.extraError = r.error; return; }
      s.calib = r;
      s.extraDir = "";
    },
    // --- calibrate an arm in the page (LeRobot's steps; see armlab/calibsession.py) ------------
    setupCalActive() { return Boolean(this.setup.cal.role); },
    setupCalState() { return (this.setup.cal.status && this.setup.cal.status.state) || "idle"; },
    async setupCalCall(path, body) {
      const c = this.setup.cal;
      c.busy = true;
      c.error = "";
      const r = await this.setupApi("POST", path, body, 60000);
      c.busy = false;
      if (!r.ok) { c.error = r.error; await this.setupCalRefresh(); return false; }
      this.setupCalShow(r);
      return true;
    },
    setupCalShow(status) {
      const c = this.setup.cal;
      c.status = status;
      const pose = Object.create(null);
      if (status && status.joints && status.homed) {
        for (const [name, j] of Object.entries(status.joints)) {
          if (name === "gripper") {
            const span = (j.max || 0) - (j.min || 0);
            pose[name] = span > 0 ? ((j.raw - j.min) / span) * 100 : 50;
          } else pose[name] = j.deg;
        }
      } else {
        for (const name of CAL_JOINTS) pose[name] = name === "gripper" ? 50 : 0; // the middle pose
      }
      calPose = { follower: pose, leader: Object.create(null) };
      // Ask again while the arm is live: one request at a time, never a setInterval (hidden tabs
      // throttle timers, and a slow answer must not pile requests up).
      const live = ["ready", "recording"].includes(status && status.state);
      if (live && !calPoll) calPoll = setTimeout(() => { calPoll = null; this.setupCalRefresh(); }, 100);
      if (status && status.state === "saved" && status.result) {
        const role = status.role;
        if (role === "follower") this.setup.followerId = status.result.id;
        else this.setup.leaderId = status.result.id;
        this.setupLoadCalibration();
        this.setupCheckCalibration(role); // the motors now hold the new file: show it matching
      }
    },
    async setupCalRefresh() {
      const r = await this.setupApi("GET", "/api/setup/calibrate/status");
      if (r.ok && r.state !== "idle") {
        // A role check: the answer may be about a calibration this panel did not open.
        if (this.setupCalActive() && (!r.role || r.role === this.setup.cal.role)) this.setupCalShow(r);
      }
      else if (!r.ok && this.setupCalActive() && !calPoll) {
        calPoll = setTimeout(() => { calPoll = null; this.setupCalRefresh(); }, 500); // retry
      }
    },
    setupCalOpen(role) {
      const c = this.setup.cal;
      Object.assign(c, { role, status: null, error: "", held: false, overwrite: false });
      const device = (this.setup.mode === "update" ? this.setup.updateName : this.setup.name) || "so101";
      c.id = `${device.trim()}_${role}`;
      this.setupCalShow(null);
    },
    async setupCalStart() { await this.setupCalCall("/api/setup/calibrate/start", { role: this.setup.cal.role }); },
    async setupCalHome() { await this.setupCalCall("/api/setup/calibrate/home"); },
    async setupCalFinish() { await this.setupCalCall("/api/setup/calibrate/finish"); },
    async setupCalSave() {
      const c = this.setup.cal;
      await this.setupCalCall("/api/setup/calibrate/save", { id: c.id.trim(), overwrite: c.overwrite });
    },
    async setupCalCancel() {
      if (["ready", "recording", "recorded"].includes(this.setupCalState())) {
        await this.setupCalCall("/api/setup/calibrate/cancel");
      }
    },
    setupCalClose() {
      if (["ready", "recording", "recorded"].includes(this.setupCalState())) return;
      if (calPoll) { clearTimeout(calPoll); calPoll = null; }
      this.setup.cal.role = null;
    },
    setupCalExists() {
      const c = this.setup.cal;
      return Boolean(c.role && (this.setup.calib[c.role] || []).includes(c.id.trim()));
    },
    setupCalRows() {
      const st = this.setup.cal.status;
      return CAL_JOINTS.map((name) => {
        const j = (st && st.joints && st.joints[name]) || {};
        const full = st && (st.full_turn || []).includes(name);
        return {
          name, full,
          now: Number.isFinite(j.deg) ? `${j.deg.toFixed(1)}°` : "–",
          min: full ? "0" : (Number.isFinite(j.min_deg) ? `${j.min_deg.toFixed(1)}°` : "–"),
          max: full ? "360" : (Number.isFinite(j.max_deg) ? `${j.max_deg.toFixed(1)}°` : "–"),
          steps: full ? "4095" : (Number.isFinite(j.max) ? String(j.max - j.min) : "–"),
          // where the bar shows the recorded range (percent of the -180..180 scale)
          left: full || !Number.isFinite(j.min_deg) ? 0 : (j.min_deg + 180) / 3.6,
          width: full ? 100 : (Number.isFinite(j.max_deg) ? Math.max(0.5, (j.max_deg - j.min_deg) / 3.6) : 0),
          at: Number.isFinite(j.deg) ? (j.deg + 180) / 3.6 : null,
        };
      });
    },
    setupMount3d(el) {
      if (el.dataset.mounted) return;
      if (typeof window.armlabMount3d !== "function") { setTimeout(() => this.setupMount3d(el), 300); return; }
      el.dataset.mounted = "1";
      window.armlabMount3d(el, () => calPose);
    },
    // K3a: write a calibration file to the motors (the follower goes limp while torque is off).
    async setupWriteFile(role, id) {
      const s = this.setup;
      s.writing[role] = true;
      s.checkError[role] = "";
      const r = await this.setupApi("POST", "/api/setup/calibration/write", { role, id }, 60000);
      s.writing[role] = false;
      s.writeAsk = null;
      if (!r.ok) { s.checkError[role] = r.error; return; }
      await this.setupCheckCalibration(role);
    },
    setupCheckText(role) {
      const c = this.setup.check[role];
      if (!c) return "";
      if (c.matches.length === 1) return T.setup.calibMatch(c.matches[0]);
      if (c.matches.length > 1) return T.setup.calibSeveralMatch(c.matches.join(", "));
      return T.setup.calibNoMatch;
    },
    // The chosen id is not the one the motors hold: Connect would refuse it.
    setupCheckWarning(role) {
      const c = this.setup.check[role];
      const id = (role === "follower" ? this.setup.followerId : this.setup.leaderId).trim();
      return c && c.matches.length && !c.matches.includes(id) ? T.setup.calibNotThis(id) : "";
    },
    setupCalibrationMissing(role) {
      const id = role === "follower" ? this.setup.followerId : this.setup.leaderId;
      return !this.setup.calib[role].includes(id.trim());
    },

    setupCanSave() {
      const s = this.setup;
      const name = s.mode === "update" ? s.updateName : s.name.trim();
      return this.setupPortsDone() && name && s.followerId.trim() && s.leaderId.trim() && !s.busy &&
        !this.setupCameraRefused();
    },
    async setupSave() {
      const s = this.setup;
      s.busy = true;
      s.error = "";
      const cameras = s.drafts.filter((d) => String(d.path).trim()).map((d) => ({
        name: d.name, path: String(d.path).trim(), width: Number(d.width), height: Number(d.height), fps: Number(d.fps),
        fourcc: d.fourcc || null,
      }));
      const update = s.mode === "update";
      const r = await this.setupApi("POST", "/api/setup/save", {
        name: update ? s.updateName : s.name.trim(), update,
        follower_id: s.followerId.trim(), leader_id: s.leaderId.trim(), cameras,
      });
      s.busy = false;
      if (r.ok) { s.saved = r; s.step = "done"; }
      else s.error = r.error;
    },
};
