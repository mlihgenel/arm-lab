"use strict";
// The recording form and session.

const recordMixin = {
    // --- recording ----------------------------------------------------------------------------
    recordingActive() {
      return RECORD_STATES.includes(this.status.state) && Boolean((this.status.job || {}).dataset);
    },
    checksOpen: false, // the finished checklist, unfolded by hand
    recordEnds: 0,
    recordResult: null, // {id, name, text} of the recording that just ended
    // ``loaded``: the dataset list being read anew. The count is what the dataset holds now, so
    // discarded episodes are not in it; after an emergency stop or an error the banner speaks.
    async observeRecordingEnd(before, loaded) {
      this.recordResult = null;
      const request = this.datasetsRequest;
      const end = ++this.recordEnds; // a later recording, or another page, ends this one's turn
      const ended = () => this.status.state === "IDLE" && end === this.recordEnds;
      if (!before.dataset || !RECORD_STATES.includes(before.state) || !ended()) return;
      await loaded;
      if (request !== this.datasetsRequest && ended()) await this.loadDatasets(); // a newer question replaced ours
      if (this.datasetsError || !ended()) return;
      const row = this.datasetRows().find((d) => d.name === before.dataset && d.writable);
      this.recordResult = { id: row?.id || null, name: before.dataset,
        text: row ? T.recordResult(row.episodes) : T.recordNothing };
    },
    resultRow() { return this.datasetRows().find((d) => d.id === this.recordResult?.id) || null; },
    recordMore() {
      const row = this.resultRow();
      this.recordResult = null;
      if (row) this.continueRecording(row);
    },
    newRecording() {
      const first = defaultDatasetName();
      let name = first;
      for (let n = 2; this.datasetExists(name); n++) name = `${first}_${n}`;
      this.recordResult = null;
      this.form = { ...this.form, dataset: name, append: false };
      this.recordFormChanged();
      this.saveForm();
    },
    // The dataset that already has the name in the form, when episodes can be added to it.
    appendableRow() {
      if (this.form.append) return null;
      return this.datasetRows().find((d) => d.name === this.form.dataset && d.canContinue) || null;
    },
    recordEstimate() {
      const { episodes, episode_s: seconds } = this.form;
      if (this.formErrors().episodes || this.formErrors().episode_s) return "";
      return T.recordEstimate(roughTime(episodes * seconds));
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
    // Agent refusals use the existing code and message; a generic RANGE/BUSY is not a field error.
    recordErrorField(command, reply) {
      if (!["record_start", "record_next"].includes(command) || reply?.type !== "error") return null;
      if (!["range", "busy"].includes(reply.code)) return null;
      // Said after a problem that was found when the arm was already held.
      const message = (reply.message || "").replace(/\. Teleop was stopped\.$/, "");
      if (reply.code === "range" && message.startsWith("not enough disk space:")) return "disk";
      if (message === "camera not connected; recording needs a camera" ||
          message === "camera not delivering frames: reconnect the camera" ||
          /^Cameras? .+ sends? no frames: check the cable, /.test(message)) return "camera";
      if (command === "record_next") return message === "episode must be at least 1 s" ? "next" : null;
      if (message === "a job or command is working on this dataset" ||
          message.startsWith("dataset name:") || /^dataset '.+' already exists$/.test(message) ||
          message.startsWith("cannot continue:")) return "dataset";
      if (message.startsWith("task description must be")) return "task";
      if (message.startsWith("episode count must be")) return "episodes";
      if (message.startsWith("episode duration must be")) return "episode_s";
      if (message.startsWith("countdown must be")) return "countdown_s";
      if (message === "episode count and durations must be numbers" || message === "append must be true or false" ||
          message === "only_successes must be true or false") return "form";
      return null;
    },
    recordErrorMatches(command, field, args) {
      if (command === "record_next") return (args.expected_phase_token ?? null) === (this.job().phase_token ?? null);
      const f = this.form;
      if (field === "camera") return true;
      if (field === "disk") return f.episode_s === args.episode_s;
      if (field === "dataset") return f.dataset === args.dataset && Boolean(f.append) === args.append &&
        (!f.append || f.dataset_id === args.dataset_id);
      if (field === "task") return String(f.task).trim() === args.task;
      if (field === "form") return ["episode_s", "countdown_s", "episodes"].every(k => f[k] === args[k]) && Boolean(f.append) === args.append &&
        (args.only_successes === undefined || Boolean(f.only_successes) === args.only_successes);
      return f[field] === args[field];
    },
    recordCameraHealthy() {
      const cameras = Object.values(this.status.cameras || {});
      return this.cameraReachable() && !this.status.worker_stale && !this.status.camera?.problem &&
        (cameras.length ? cameras.every(c => c.ready === true && !c.problem) :
          Number.isFinite(this.status.camera?.age_ms) && this.status.camera.age_ms <= 200);
    },
    handleRecordRefusal(command, args, reply) {
      const field = this.recordErrorField(command, reply);
      if (!field) return false;
      if (this.recordErrorMatches(command, field, args)) {
        this.recordErrors[`${command}:${field}`] = { command, field, args, text: reply.message,
          free: this.status.host?.disk_free_gb, cameraHealthy: this.recordCameraHealthy() };
      }
      return true; // a late refusal for an edited field still belongs in the log, not a global toast
    },
    clearRecordErrors(command) {
      for (const [key, error] of Object.entries(this.recordErrors)) {
        if (error.command === command) delete this.recordErrors[key];
      }
    },
    recordFormChanged() {
      for (const [key, error] of Object.entries(this.recordErrors)) {
        if (!this.recordErrorMatches(error.command, error.field, error.args)) delete this.recordErrors[key];
      }
    },
    clearResolvedRecordErrors() {
      this.recordFormChanged();
      for (const [key, error] of Object.entries(this.recordErrors)) {
        if (error.field === "camera") {
          const healthy = this.recordCameraHealthy();
          if (healthy && !error.cameraHealthy) delete this.recordErrors[key];
          else error.cameraHealthy = healthy;
        } else if (error.field === "disk" && error.command === "record_start") {
          const free = this.status.host?.disk_free_gb;
          const known = Number.isFinite(free) && Object.keys(this.cfg?.cameras || {}).length && this.cfg?.loop?.record_hz;
          if (known && (!Number.isFinite(error.free) || free > error.free) && this.diskCheck().ok) delete this.recordErrors[key];
        }
      }
    },
    recordError(command, field) {
      const error = this.recordErrors[`${command}:${field}`];
      return error && this.recordErrorMatches(command, field, error.args) ? error.text : "";
    },
    recordFieldError(field) {
      return this.formErrors()[field] || this.recordError("record_start", field);
    },
    justRecorded() {
      return Boolean(this.recordResult?.id) && !this.form.append && this.form.dataset === this.recordResult.name;
    },
    // The form keeps the name of the recording that just ended: that is no mistake of the user.
    nameError() { return this.justRecorded() ? "" : this.recordFieldError("dataset"); },
    nameHint() { return this.justRecorded() ? T.justRecorded : T.datasetHint; },
    formValid() { return Object.values(this.formErrors()).every((x) => !x); },
    recordingUnavailable() {
      if (this.cfg && "recording_unavailable" in this.cfg) return this.cfg.recording_unavailable || "";
      return this.status.sim || this.cfg?.sim ? T.recordWait : "";
    },
    recordStartEnabled() {
      return !this.recordingUnavailable() && this.allowed("record_start") && this.formValid() && !this.restSaveConfirming;
    },
    // Under Start recording: what is in the way, or what happens to the running teleop.
    recordNote() {
      if (this.recordingUnavailable()) return this.recordingUnavailable();
      const { state, worker_stale: stale, transitioning } = this.status;
      if (stale) return T.workerOffline;
      if (this.pendingCommand) return this.pendingCommand === "record_start" ? T.recordOpening : T.recordWait;
      if (transitioning || !this.statusReady) return T.recordWait;
      if (MOVING_STATES.includes(state)) return T.recordBusy[state];
      if (!this.operator) return T.viewOnlyWhy;
      if (!this.allowed("record_start")) return T.recordChecks;
      if (this.restSaveConfirming) return T.recordRestAsked;
      if (!this.formValid()) return this.justRecorded() ? T.justRecorded : T.recordFields;
      return state === "TELEOP" ? T.recordFromTeleop : "";
    },
    checksHeading() {
      if (this.recordingUnavailable() || !this.preflightReady()) return T.recordChecksTitle;
      return `✔ ${MOVING_STATES.includes(this.status.state) ? T.checksPassed : T.readyToRecord}`;
    },
    async recordStart() {
      if (!this.recordStartEnabled()) return;
      this.saveForm();
      const f = this.form;
      const args = {
        dataset: f.dataset, task: String(f.task).trim(), episodes: f.episodes,
        episode_s: f.episode_s, countdown_s: f.countdown_s, append: Boolean(f.append),
        dataset_id: f.append ? f.dataset_id : undefined,
        only_successes: this.isSimMode() ? Boolean(f.only_successes) : undefined,
      };
      const result = await this.cmd("record_start", args);
      if (result?.type === "ack" && this.recordErrorMatches("record_start", "dataset", args)) {
        this.form.append = false;
      }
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
    // Another place for the simulated cube, if the user does not like the one it was given.
    resetSceneEnabled() { return this.isSimMode() && this.phase() === "ready" && this.allowed("sim_reset"); },
    resetScene() {
      if (this.resetSceneEnabled()) this.cmd("sim_reset");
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
      if (j.frame < j.min_frames_to_save) return T.recordStopShort;
      return typeof j.failed_takes === "number" && j.cube_in_bin === false ? T.recordStopDrop : T.recordStopSave;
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
      if (this.trainCancelAsk) return `train-cancel:${this.trainCancelAsk}`;
      if (this.runMoveAsk) return "run-move";
      if (this.trainReview) return "train"; // what a paid training costs
      if (this.settingsLimitAsk) return "settings-limit";
      if (this.trashEmptyAsk) return "trash-empty";
      if (this.hubAsk) return "hub-login";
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
      this.trainReview = null;
      this.trainCancelAsk = null;
      this.runMoveAsk = null;
      this.settingsLimitAsk = null;
      this.trashEmptyAsk = null;
      this.hubAsk = null;
      if (this.setup) this.setup.writeAsk = null;
    },
    toggleAudio() {
      audioEnabled = !audioEnabled;
      this.audioOn = audioEnabled;
      try { localStorage.setItem(AUDIO_KEY, audioEnabled ? "on" : "off"); } catch (e) { /* ignore */ }
      ensureAudio();
      if (audioEnabled) beep(880, 0.08);
    },
    observeDiscardEvent(status) {
      // These sentences are emitted by the agent only after discard_episode succeeds. Other
      // camera problems, refusal messages and short frames do not prove that an episode was lost.
      const match = (status.message || "").match(/(?:^|; )((?:Camera(?: ['"].*?['"])?|Cameras .+?) lost: episode [0-9]+ was discarded\. Reconnect the camera, then record it again\.|The (?:cube was not in the bin|pencil was not in the holder), so this episode was not kept\.)(?=$|; )/);
      const note = match?.[1] || "";
      if (!note) {
        // A new take with a cleared agent note can later discard the same episode index again.
        if (status.job?.phase === "recording" || !status.job?.dataset) this.discardEvent = "";
        return;
      }
      // The previous warning may still be in the snapshot just as the next take starts.
      if (status.job?.phase === "recording" || this.discardEvent === note) return;
      this.discardEvent = note;
      this.addNote(note);
      this.announce(note, true);
    },
    recEpisodeText() {
      const j = this.status.job || {};
      const n = typeof j.episode === "number" ? j.episode + 1 : T.none;
      return T.episodeProgress(n, j.episodes_total ?? T.none, j.episodes_saved ?? 0);
    },
    // Simulation only: where the cube is while an episode is recorded.
    cubeText() {
      const there = this.job().cube_in_bin;
      return this.phase() === "recording" && typeof there === "boolean" ? this.inScene(T.cubeInBin(there)) : "";
    },
    failedTakesText() {
      const n = this.job().failed_takes;
      return n > 0 ? T.failedTakes(n) : "";
    },
    lastEpisodeMotion() {
      const still = this.job().last_episode?.still_joints || [];
      const body = ["shoulder_pan.pos", "shoulder_lift.pos", "elbow_flex.pos", "wrist_flex.pos", "wrist_roll.pos"];
      const armStill = body.every((joint) => still.includes(joint));
      const gripperStill = still.includes("gripper.pos");
      const joints = still.filter((joint) => joint !== "gripper.pos")
        .map((joint) => joint.replace(/\.pos$/, "").replaceAll("_", " "));
      return {
        warning: armStill || gripperStill,
        text: [armStill ? T.episodeArmStill : "", gripperStill ? T.episodeGripperStill : "",
          !armStill && joints.length ? T.episodeJointsStill(joints) : ""].filter(Boolean),
      };
    },
    lastEpisodeText() {
      const e = this.job().last_episode;
      return e ? [this.inScene(T.lastEpisode(e)), ...this.lastEpisodeMotion().text].join(" · ") : "";
    },
    recPhaseText() { return T.recPhases[this.phase()] || this.phase() || T.none; },
    recFrameText() {
      const j = this.status.job || {};
      return `${j.frame ?? 0} ${T.frames}`;
    },
};
