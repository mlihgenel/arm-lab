"use strict";
// Setup mode: the first-run wizard (Ports → Cameras → Calibration → Save). The agent runs with no
// arm; this page only lists USB ports (the user pulls a cable, the list changes), previews a
// camera when asked, and writes the device file. Nothing here moves an arm.

const SETUP_STEPS = ["ports", "cameras", "calibration", "save"];

function blankCamera(index) {
  return {
    name: index === 0 ? "front" : `camera${index + 1}`, path: "", width: 640, height: 480, fps: 30,
    image: "", facts: null, error: "", busy: false,
  };
}

const setupMixin = {
    setup: {
      step: "ports", ports: [], roles: {}, pending: null, removed: {}, error: "", busy: false,
      cameras: { found: [], listed: false, hint: "" }, drafts: [blankCamera(0)],
      calib: { dir: "", follower: [], leader: [] }, followerId: "", leaderId: "",
      name: "so101", saved: null,
    },

    setupMode() { return Boolean(this.cfg && this.cfg.setup); },

    // Always POST/GET with the tab credential. A POST needs the operator tab: take control first.
    async setupApi(method, path, body) {
      if (method === "POST" && !this.operator) await this.changeControl("take");
      try {
        const r = await panelFetch(path, {
          method,
          headers: body === undefined ? {} : { "Content-Type": "application/json" },
          body: body === undefined ? undefined : JSON.stringify(body),
          signal: AbortSignal.timeout(20000),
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
    setupGo(step) { this.setup.error = ""; this.setup.step = step; },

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
      if (r.found.length && !this.setup.drafts[0].path) this.setup.drafts[0].path = r.found[0];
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
      d.facts = { width: r.width, height: r.height, fps: r.fps };
    },
    setupCameraFacts(d) {
      return d.facts ? T.setup.cameraFacts(d.facts.width, d.facts.height, d.facts.fps) : "";
    },

    async setupLoadCalibration() {
      const r = await this.setupApi("GET", "/api/setup/calibration");
      if (!r.ok) return;
      this.setup.calib = r;
      if (!this.setup.followerId) this.setup.followerId = r.follower[0] || "follower_arm";
      if (!this.setup.leaderId) this.setup.leaderId = r.leader[0] || "leader_arm";
    },
    setupCalibrationMissing(role) {
      const id = role === "follower" ? this.setup.followerId : this.setup.leaderId;
      return !this.setup.calib[role].includes(id.trim());
    },

    setupCanSave() {
      const s = this.setup;
      return this.setupPortsDone() && s.name.trim() && s.followerId.trim() && s.leaderId.trim() && !s.busy;
    },
    async setupSave() {
      const s = this.setup;
      s.busy = true;
      s.error = "";
      const cameras = s.drafts.filter((d) => String(d.path).trim()).map((d) => ({
        name: d.name, path: String(d.path).trim(), width: Number(d.width), height: Number(d.height), fps: Number(d.fps),
      }));
      const r = await this.setupApi("POST", "/api/setup/save", {
        name: s.name.trim(), follower_id: s.followerId.trim(), leader_id: s.leaderId.trim(), cameras,
      });
      s.busy = false;
      if (r.ok) { s.saved = r; s.step = "done"; }
      else s.error = r.error;
    },
};
