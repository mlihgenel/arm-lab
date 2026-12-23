"use strict";
// Status texts, calibration, health, banners and device config.

function configModeKey(value) {
  return value?.mode ? `${value.mode}:${value.generation ?? 0}` : null;
}

const healthMixin = {
    stateLabel() { return this.status.state || T.none; },
    badgeClass() { return this.status.worker_stale ? "" : BADGE[this.status.state] || ""; },
    hzText() { return this.status.hz == null ? `${T.none} Hz` : `${this.status.hz.toFixed(1)} Hz`; },
    // A marker on a joint strip where the saved rest pose is.
    restMarkStyle(name) {
      const value = this.status.rest?.positions?.[name];
      return this.restValid() && Number.isFinite(value) ? `left:${jointPercent(value, name)}%` : "display:none";
    },
    jointNames() {
      const status = this.status;
      return memoized(status, "jointNames", () => jointNames(status.joints));
    },
    calibRows() {
      const status = this.status;
      return memoized(status, "calibRows", () => ARMS.map((arm) => {
        const sample = status.calibration?.[arm];
        return {
          arm,
          id: sample?.id || T.none,
          mark: sample?.match === true ? "✔" : sample?.match === false ? "✘" : T.none,
          bad: sample?.match === false,
          good: sample?.match === true,
          sha: sample?.sha256 ? sample.sha256.slice(0, 8) : T.none,
        };
      }));
    },
    calibMismatchArms() {
      const status = this.status;
      return memoized(status, "calibMismatchArms", () => Object.entries(status.calibration || {})
        .filter(([, sample]) => sample?.match === false).map(([arm]) => arm));
    },
    calibDiffRows() {
      const status = this.status;
      return memoized(status, "calibDiffRows", () => {
        const rows = [];
        for (const arm of this.calibMismatchArms()) {
          for (const [joint, fields] of Object.entries(status.calibration[arm].diff || {})) {
            for (const [field, pair] of Object.entries(fields || {})) {
              rows.push({ key: `${arm}/${joint}/${field}`, arm, joint, field,
                file: pair?.[0] ?? T.none, motor: pair?.[1] ?? T.none });
            }
          }
        }
        return rows;
      });
    },
    // One "both" button when every arm mismatches, otherwise one button per mismatching arm.
    calibWriteTargets() {
      const status = this.status;
      return memoized(status, "calibWriteTargets", () => {
        const bad = this.calibMismatchArms();
        if (ARMS.every((a) => bad.includes(a))) return [{ arm: "both", label: T.calibWrite }];
        return bad.map((arm) => ({ arm, label: `${T.calibWrite} (${arm})` }));
      });
    },

    healthRows() {
      const status = this.status;
      const samples = status.health_samples;
      const ready = this.statusReady;
      const limits = JSON.stringify([this.tempLimits(), ...ARMS.map((arm) => this.voltLimits(arm))]);
      return memoized(status, `healthRows:${ready}:${limits}`, () => ARMS.map((arm) => {
        const voltLevel = this.voltRow(arm).level;
        const levels = this.tempCells(arm).map((cell) => cell.level);
        const hotLevel = levels.includes("stop") ? "stop" : levels.includes("warn") ? "warn" : "";
        const v = status.voltage_v?.[arm];
        const temps = Object.entries(status.temp_c?.[arm] || {}).filter(([, value]) => Number.isFinite(value));
        const hottest = temps.reduce((best, entry) => !best || entry[1] > best[1] ? entry : best, null);
        const sample = samples?.[arm];
        const age = typeof sample?.age_ms === "number" ? `${(sample.age_ms / 1000).toFixed(1)} s` : "";
        const last = sample?.live === false || !ready;
        return {
          arm, voltLevel, hotLevel,
          voltWord: T.voltWords[voltLevel] || "",
          hotWord: T.hotWords[hotLevel] || "",
          volt: typeof v === "number" ? `${v.toFixed(1)} V` : T.none,
          hotShort: hottest ? `${hottest[1].toFixed(0)} °C` : T.none,
          hotJoint: hottest ? T.jointLabels[hottest[0]] || hottest[0] : "",
          hot: hottest ? `${hottest[0]} · ${hottest[1].toFixed(1)} °C` : T.none,
          age: age && last ? `${T.lastMeasurement} · ${age}` : age,
          suspect: sample?.suspect_joints?.join(", ") || "",
        };
      }), samples);
    },

    bannerShown() {
      const s = this.status;
      return s.state === "ERROR" || Boolean(s.failure_hint) || Boolean(s.message);
    },
    bannerClass() {
      return this.status.state === "ERROR" || this.status.failure_hint ? "danger" : "warn";
    },
    cameraReconnectShown() {
      const s = this.status;
      if (!this.allowed("camera_reconnect") || !s.camera?.problem) return false;
      return s.state !== "RESETTING" || this.phase() === "ready";
    },
    errorText(s = this.status) {
      if (s.failure_hint === "sim_lost" || (s.sim && s.failure_hint === "port_swap")) return s.message || T.hints[s.failure_hint];
      const hint = s.failure_hint ? (T.hints[s.failure_hint] || s.failure_hint) : "";
      return [hint, s.message].filter(Boolean).join(" — ") || s.state;
    },

    // --- device config (name, safety thresholds) ---------------------------------------------
    async loadConfig() {
      const expected = configModeKey(this.statusReady ? this.status : null);
      if (this.cfg && (!expected || configModeKey(this.cfg) === expected)) return;
      if (this.configPending && (this.configPending.key === expected || this.configPending.key === null)) return;
      if (this.configRetryKey === expected && Date.now() < this.configRetryAt) return;
      const id = ++this.configRequest;
      this.configPending = { id, key: expected };
      try {
        const r = await panelFetch("/api/config", { signal: AbortSignal.timeout(POST_TIMEOUT_MS) });
        if (!r.ok) throw new Error("config unavailable");
        const data = await r.json();
        if (id !== this.configRequest) return;
        const current = configModeKey(this.statusReady ? this.status : null);
        if (current && configModeKey(data) !== current) return;
        const previous = this.cfg;
        this.cfg = data;
        this.configRetryAt = 0;
        if (previous && configModeKey(previous) !== configModeKey(data)) {
          this.doctorReport = null;
          this.doctorCheckedAt = "";
          clearTimeout(this.doctorTimer);
          this.doctorCooldown = false;
        }
        if (data.setup || data.mode === "setup") {
          this.enterSetup();
        } else if (previous && (previous.setup || previous.mode === "setup")) {
          this.leaveSetup();
          this.loadDatasets();
        } else if (!previous) this.route();
      } catch (e) {
        if (id === this.configRequest) {
          this.configRetryKey = expected;
          this.configRetryAt = Date.now() + 1000;
        }
      } finally {
        if (id === this.configRequest) this.configPending = null;
      }
    },
    deviceName() { return (this.cfg && this.cfg.name) || ""; },
    // The computer the agent runs on: tells a local demo from a robot behind an SSH tunnel.
    machineName() { return (this.cfg && this.cfg.host) || ""; },
    stateText() { return T.stateText[this.status.state] || ""; },
    tempLimits() { return (this.cfg && this.cfg.temperature_c) || SAFETY_DEFAULTS.temperature_c; },
    voltLimits(arm) {
      return ((this.cfg && this.cfg.voltage_v) || SAFETY_DEFAULTS.voltage_v)[arm] ||
        SAFETY_DEFAULTS.voltage_v[arm];
    },

    // --- schematic pose ----------------------------------------------------------------------
    pose(arm) {
      const status = this.status;
      return memoized(status, `pose:${arm}`, () => posePoints(status.joints?.[arm]));
    },
    poseShown() { return Boolean(this.pose("follower") || this.pose("leader")); },
    dialShown(arm, joint) {
      return Number.isFinite(this.status.joints?.[arm]?.[joint]);
    },

    // --- health: per-servo temperature cells and supply voltage ------------------------------
    tempCells(arm) {
      const status = this.status;
      const lim = this.tempLimits();
      return memoized(status, `tempCells:${arm}`, () => Object.entries(status.temp_c?.[arm] || {}).map(([joint, v]) => {
        const ok = Number.isFinite(v);
        const level = !ok ? "" : v >= lim.stop ? "stop" : v >= lim.warn ? "warn" : "";
        // Heat tint from 20 °C (none) to the warning threshold (full).
        const heat = ok ? Math.max(0, Math.min(1, (v - 20) / Math.max(1, lim.warn - 20))) : 0;
        return { joint, label: T.jointLabels[joint] || joint, text: ok ? v.toFixed(0) : T.none,
          level, heat: Math.round(heat * 100) };
      }), lim);
    },
    voltRow(arm) {
      const status = this.status;
      const lim = this.voltLimits(arm);
      return memoized(status, `voltRow:${arm}`, () => {
        const v = status.voltage_v?.[arm];
        const lo = lim.stop * 0.95;
        const hi = lim.warn * 1.25;
        const pct = (x) => Math.max(0, Math.min(100, ((x - lo) / (hi - lo)) * 100));
        const ok = Number.isFinite(v);
        return {
          text: ok ? v.toFixed(1) : T.none,
          level: !ok ? "" : v <= lim.stop ? "stop" : v <= lim.warn ? "warn" : "",
          fill: ok ? pct(v) : 0,
          warnAt: pct(lim.warn),
          stopAt: pct(lim.stop),
          scale: T.voltScale(lim.warn, lim.stop),
        };
      }, lim);
    },

    versionText() {
      const v = this.status.versions || {};
      const commit = v.lerobot_commit ? ` (${String(v.lerobot_commit).slice(0, 8)})` : "";
      return `${T.versions}: agent ${v.agent || T.none} · lerobot ${v.lerobot || T.none}${commit}`;
    },
};
