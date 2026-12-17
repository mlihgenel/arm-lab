"use strict";
// Installation checks run on the agent's computer only after a deliberate click.
const doctorMixin = {
    doctorReport: null,
    doctorCheckedAt: "",
    doctorBusy: false,
    doctorCooldown: false,
    doctorTimer: null,
    doctorUnavailable: false,
    doctorError: "",
    async loadDoctor(run = false) {
      if (this.doctorBusy || (run && (this.doctorCooldown || this.doctorUnavailable))) return;
      this.doctorBusy = true;
      this.doctorError = "";
      try {
        const response = await panelFetch("/api/doctor", { method: run ? "POST" : "GET" });
        if (response.status === 404) {
          this.doctorUnavailable = true;
          this.doctorReport = null;
          this.doctorCheckedAt = "";
          return;
        }
        if (!response.ok) throw new Error(T.doctor.failed);
        const payload = await response.json();
        this.doctorUnavailable = false;
        this.doctorReport = payload.report;
        this.doctorError = payload.error || "";
        this.doctorCheckedAt = Number.isFinite(payload.age_s)
          ? new Date(Date.now() - payload.age_s * 1000).toLocaleString("en-GB") : "";
        clearTimeout(this.doctorTimer);
        this.doctorCooldown = payload.retry_after_s > 0;
        if (this.doctorCooldown) {
          this.doctorTimer = setTimeout(() => { this.doctorCooldown = false; }, payload.retry_after_s * 1000);
        }
      } catch (e) {
        this.doctorError = T.doctor.failed;
      } finally {
        this.doctorBusy = false;
      }
    },
};
