"use strict";
// Robot controls: disconnect, rest pose, park, calibration write.

const controlMixin = {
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
};
