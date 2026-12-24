"use strict";
// Robot controls: disconnect, rest pose, park, calibration write.

const controlMixin = {
    // --- the one main button of the Control page ----------------------------------------------
    mainLabel: null, // what the button said on the last status
    mainWaiting: false, // it just changed: a second click was meant for the old label
    mainChanges: 0,
    mainAction() {
      const state = this.status.state;
      if (RECORD_STATES.includes(state)) {
        return { command: null, label: T.goToRecording, enabled: true, href: "#/record", note: "" };
      }
      const command = { DISCONNECTED: "connect", ERROR: "connect", IDLE: "teleop_start" }[state] || null;
      return {
        command,
        label: T.mainAction[state] || T.connect,
        enabled: Boolean(command) && !this.mainWaiting && this.allowed(command),
        href: null,
        note: state === "ESTOP" ? T.unlockFirst
          : command && this.statusReady && !this.operator ? T.viewerNote : "",
      };
    },
    // Called with every status. Connect turns into Start teleop in the same place.
    observeMainAction() {
      const label = this.mainAction().label;
      const changed = this.mainLabel !== null && label !== this.mainLabel;
      this.mainLabel = label;
      if (!changed) return;
      this.mainWaiting = true;
      const change = ++this.mainChanges;
      setTimeout(() => { if (change === this.mainChanges) this.mainWaiting = false; }, MAIN_ACTION_WAIT_MS);
    },
    runMainAction(event) {
      if (event?.detail > 1) return; // the second click of a double click
      const action = this.mainAction();
      if (action.command && action.enabled) return this.cmd(action.command);
    },
    // Saving is possible in IDLE only: a question left open would be hidden and keep the keys.
    dropStaleRestQuestion() { if (this.status.state !== "IDLE") this.restSaveConfirming = false; },
    restOffered() { return this.status.state === "IDLE" && !this.restValid(); },
    restOfferText() { return this.status.rest?.available ? this.restText() : T.restOffer; },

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
    virtualPort(role) {
      if (!(this.status.sim || this.cfg?.sim)) return false;
      const port = this.cfg?.teleop?.port || "";
      return role === "follower" || port.startsWith("mock") || port.startsWith("/dev/mock");
    },
    portRows() {
      const ports = this.status.ports || {};
      return ARMS.filter((r) => r in ports).map((role) => ({
        role,
        present: ports[role],
        text: this.virtualPort(role) ? `${T.virtualPortRole[role]}: ${T.virtualPort}` :
          `${T.portRole[role]}: ${ports[role] ? T.portPresent : T.portMissing}`,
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
      if (s === "PARKING") return this.phase() === "to_start" ? T.phaseToStart : T.phaseParking;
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

    // The simulated gripper turned like the leader's handle: where a wrist reads 0 comes from its
    // calibration, so only the person at the arm can see whether they match.
    turnGripper() {
      this.cmd("sim_gripper", { turn: ((this.status.sim_gripper_turn || 0) + 270) % 360 });
    },
    // What is on the simulated table. Only for the next connection: the process starts with it.
    sceneNames() { return Object.keys(T.sim.scenes); },
    sceneWhy() {
      if (this.status.state !== "DISCONNECTED") return T.sim.sceneConnected;
      return this.operator ? "" : T.viewOnlyWhy;
    },
    chooseScene(scene) {
      if (scene !== this.status.sim_scene && this.allowed("sim_scene")) this.cmd("sim_scene", { scene });
    },
    inScene(text, scene = this.status.sim_scene || "cube") { return sceneText(text, scene); },
    // --- switching between the real and the simulated arm: never connects one ----------------
    simSwitching: false,
    isSimMode() { return Boolean(this.statusReady ? this.status.sim : this.cfg?.sim); },
    simSwitchShown() { return Boolean(this.cfg?.sim_switch_available); },
    simSwitchReason() {
      if (this.simSwitching || this.status.transitioning) return T.switching;
      if (this.statusReady && !this.operator) return T.viewerNote;
      if (this.statusReady && this.status.state === "ESTOP") return T.unlockFirst;
      if (this.statusReady && this.status.state !== "DISCONNECTED") return T.simSwitchDisconnect;
      if (this.status.job?.dataset) return T.finishRecording;
      return this.cfg?.sim_switch || "";
    },
    simSwitchEnabled() {
      return this.connected && this.statusReady && this.operator && !this.status.worker_stale &&
        !this.simSwitching && !this.simSwitchReason();
    },
    async switchSim(sim) {
      const target = Boolean(sim);
      if (!this.simSwitchEnabled() || this.isSimMode() === target) return;
      this.simSwitching = true;
      try {
        const r = await panelFetch("/api/sim", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ sim: target }),
          signal: AbortSignal.timeout(POST_TIMEOUT_MS),
        });
        let data = null;
        try { data = await r.json(); } catch (e) { /* not JSON */ }
        if (!r.ok || !data?.ok) {
          this.showToast((data && data.error) || `HTTP ${r.status}`, { kind: "danger" });
        } else if (!target && this.page === "simulation") {
          location.hash = "#/control";
        }
      } catch (e) {
        this.showToast(T.netError, { kind: "danger" });
      } finally {
        this.simSwitching = false;
        this.loadConfig();
      }
    },
};
