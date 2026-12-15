"use strict";
// The recording form and session.

const recordMixin = {
    // --- recording ----------------------------------------------------------------------------
    recordingActive() {
      return RECORD_STATES.includes(this.status.state) && Boolean((this.status.job || {}).dataset);
    },
    recDotShown() { return this.status.state === "RECORDING" && this.phase() === "recording"; },
    saveForm() {
      // "append" is a one-off choice made on the Datasets page, not a preference
      try { localStorage.setItem(FORM_KEY, JSON.stringify({ ...this.form, append: false, dataset_id: undefined })); } catch (e) { /* ignore */ }
    },
    datasetExists(name) {
      return this.datasets.some((d) => d.name === name && d.root_kind === "write");
    },
    // field -> error text ("" when valid)
    formErrors() {
      const f = this.form;
      const e = {};
      const name = String(f.dataset || "");
      const exists = this.datasetExists(name);
      e.dataset = !DATASET_RE.test(name) ? T.datasetBad
        : f.append ? (exists ? "" : T.datasetMissing) : (exists ? T.datasetExists : "");
      const task = String(f.task || "").trim();
      e.task = task.length < 1 || task.length > 200 ? T.taskBad : "";
      for (const [k, [lo, hi]] of Object.entries(FORM_LIMITS)) {
        const v = f[k];
        const ok = typeof v === "number" && Number.isFinite(v) && v >= lo && v <= hi &&
          (k !== "episodes" || Number.isInteger(v));
        e[k] = ok ? "" : T.rangeBad(lo, hi);
      }
      return e;
    },
    formValid() { return Object.values(this.formErrors()).every((x) => !x); },
    recordStartEnabled() { return this.allowed("record_start") && this.formValid(); },
    recordStart() {
      if (!this.recordStartEnabled()) return;
      this.saveForm();
      const f = this.form;
      this.cmd("record_start", {
        dataset: f.dataset, task: String(f.task).trim(), episodes: f.episodes,
        episode_s: f.episode_s, countdown_s: f.countdown_s, append: Boolean(f.append),
        dataset_id: f.append ? f.dataset_id : undefined,
      });
      this.form.append = false;
    },
    job() { return this.status.job || {}; },
    // record_next: ready -> countdown; countdown -> record now; recording -> end episode early;
    // saving -> queue the next start.
    recNextEnabled() {
      const j = this.job();
      if (!this.allowed("record_next") || j.stop_requested) return false;
      const p = this.phase();
      if (p === "saving") return !j.next_queued;
      return p === "ready" || p === "countdown" || p === "recording";
    },
    recNextLabel() {
      const j = this.job();
      const fn = T.nextLabels[this.phase()];
      const n = typeof j.episode === "number" ? j.episode + 1 : T.none;
      return fn ? fn(n) : T.nextFallback;
    },
    recordNext(event) {
      if (event?.detail > 1) return;
      if (this.recNextEnabled()) return this.cmd("record_next");
    },
    rerecordEnabled() { return this.phase() === "recording" && this.allowed("record_rerecord"); },
    askRerecord() {
      if (this.rerecordEnabled()) this.rerecordConfirming = true;
    },
    confirmRerecord() {
      this.rerecordConfirming = false;
      this.cmd("record_rerecord");
    },
    stopEnabledRec() { return this.allowed("record_stop") && !this.job().stop_requested; },
    // Button: no confirm while recording (the episode is saved); Esc always asks.
    askStop(force = false) {
      if (!this.stopEnabledRec()) return;
      if (!force && this.phase() === "recording") this.recordStop();
      else this.stopConfirming = true;
    },
    recordStopLabel() {
      const j = this.job();
      if (this.phase() !== "recording" || j.min_frames_to_save == null) return T.recordStop;
      return j.frame >= j.min_frames_to_save ? T.recordStopSave : T.recordStopShort;
    },
    confirmStopText() {
      return this.phase() === "recording" && this.job().min_frames_to_save == null
        ? T.confirmStopRecording : `${this.recordStopLabel()}?`;
    },
    confirmStop() {
      this.stopConfirming = false;
      this.recordStop();
    },
    recordStop() { this.cmd("record_stop"); },
    anyConfirmOpen() {
      return this.confirmKey() !== "";
    },
    // Which confirm box is open ("" for none). A change from one box to another is a different
    // question, which the focus handling must notice (anyConfirmOpen stays true).
    confirmKey() {
      if (this.confirming) return "disconnect";
      if (this.restSaveConfirming) return "rest-save";
      if (this.calibConfirmArm) return `calib:${this.calibConfirmArm}`;
      if (this.rerecordConfirming) return "rerecord";
      if (this.stopConfirming) return "stop";
      if (this.deleteConfirm) return `delete:${this.deleteConfirm}`;
      if (this.transferReview) return "transfer"; // the list of files to send or delete
      if (this.setup && this.setup.writeAsk) return `setup-write:${this.setup.writeAsk.role}`;
      return "";
    },
    closeConfirms() {
      this.confirming = false;
      this.restSaveConfirming = false;
      this.calibConfirmArm = null;
      this.rerecordConfirming = false;
      this.stopConfirming = false;
      this.deleteConfirm = null;
      this.transferReview = null;
      if (this.setup) this.setup.writeAsk = null;
    },
    toggleAudio() {
      audioEnabled = !audioEnabled;
      this.audioOn = audioEnabled;
      try { localStorage.setItem(AUDIO_KEY, audioEnabled ? "on" : "off"); } catch (e) { /* ignore */ }
      ensureAudio();
      if (audioEnabled) beep(880, 0.08);
    },
    recEpisodeText() {
      const j = this.status.job || {};
      const n = typeof j.episode === "number" ? j.episode + 1 : T.none;
      return T.episodeProgress(n, j.episodes_total ?? T.none, j.episodes_saved ?? 0);
    },
    lastEpisodeText() {
      const e = this.job().last_episode;
      return e ? T.lastEpisode(e) : "";
    },
    recPhaseText() { return T.recPhases[this.phase()] || this.phase() || T.none; },
    recFrameText() {
      const j = this.status.job || {};
      return `${j.frame ?? 0} ${T.frames}`;
    },
};
