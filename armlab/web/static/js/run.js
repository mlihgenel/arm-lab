"use strict";
// The Run page: a trained model drives the arm. One button is always the next step: download,
// load, connect, go to the start, start. Only the last two move the arm.

const MODELS_URL = "/api/models";
const RUN_POLL_MS = 1000;
const RUN_SECONDS = [1, 300];
const RUN_LOOKS = ["2.8", "1.5", "0.8"]; // seconds between two looks at the camera
const RUN_MOVES = { home: "policy_home", start: "policy_start" };

const runMixin = {
    runRows: [],
    runLoaded: false,
    runError: false,
    runLoop: 0, // generation of the polling loop; older loops stop
    runTimer: null,
    runPick: null, // the model that is chosen
    runSeconds: "25",
    runLook: RUN_LOOKS[0],
    runBusy: false,
    runSafe: false, // the question before the first move was answered for the loaded model
    runMoveAsk: null, // the step that waits for that answer
    runKey: null, // the step of the last status
    runWaiting: false, // it just changed: a second click was meant for the old one
    runChanges: 0,

    routeRun(item) {
      if (item) this.runPick = item;
      this.runMoveAsk = null;
    },
    async loadRun() {
      clearTimeout(this.runTimer);
      const mine = ++this.runLoop;
      try {
        const r = await panelFetch(MODELS_URL);
        if (!r.ok) throw new Error(String(r.status));
        const rows = (await r.json()).models || [];
        if (mine !== this.runLoop) return;
        this.runRows = rows;
        this.runLoaded = true;
        this.runError = false;
        this.chooseRun();
      } catch (e) {
        if (mine !== this.runLoop) return;
        this.runError = true;
      }
      if (this.page === "run" && this.runRows.some((r) => this.runPulling(r))) {
        this.runTimer = setTimeout(() => this.loadRun(), RUN_POLL_MS);
      }
    },
    chooseRun() {
      if (this.runPick) return; // also when it is not in the list: the page says so
      const loaded = this.runRows.find((r) => r.id === this.status.policy?.model);
      this.runPick = (loaded || this.runRows[0])?.id || null;
    },
    runRow() { return this.runRows.find((r) => r.id === this.runPick) || null; },
    runName(row) { return row.dataset ? T.run.model(row) : T.run.practice; },
    runUnchecked() { return this.runRow()?.calibration_known === false; },
    runPulling(row) { return ["queued", "running"].includes(row.job?.state); },
    // The model that the agent holds, when it is the chosen one.
    runPolicy() {
      const p = this.status.policy;
      return p?.model && p.model === this.runPick ? p : null;
    },
    runSecondsOk() {
      const n = Number(this.runSeconds);
      return String(this.runSeconds).trim() !== "" && n >= RUN_SECONDS[0] && n <= RUN_SECONDS[1];
    },
    runLocked() { return this.runBusy || MOVING_STATES.includes(this.status.state); },

    // {key, label, enabled, why}: `why` says what is in the way, or went wrong before.
    runStep() {
      const step = (key, enabled, why = "") => ({
        key, why, label: T.run.steps[key], enabled: Boolean(enabled) && !this.runWaiting && !this.runBusy,
      });
      const { state } = this.status, row = this.runRow(), p = this.runPolicy();
      if (state === "POLICY") return step(this.phase() === "thinking" ? "thinking" : "running", false);
      if (state === "PARKING") return step("moving", false);
      if (!row) return step("load", false, this.runLoaded && this.runPick ? T.run.gone : "");
      if (RECORD_STATES.includes(state)) return step("load", false, T.run.recording);
      const mine = this.operator, why = mine ? "" : T.viewOnlyWhy;
      if (!row.downloaded) {
        if (this.runPulling(row)) {
          return { ...step("downloading", false), label: T.run.downloading(row.job.progress) };
        }
        const failed = ["failed", "lost"].includes(row.job?.state);
        return step("download", mine, why || (failed ? T.run.downloadFailed(row.job.message) : ""));
      }
      if (row.problem) return step("load", false, row.problem);
      if (p?.state === "loading") return step("loading", false);
      if (p?.state !== "ready") {
        return step("load", mine, why || (p?.state === "failed" ? T.run.failed(p.message) : ""));
      }
      if (state === "CONNECTING") return step("connecting", false);
      if (NOT_CONNECTED.includes(state)) return step("connect", this.allowed("connect"), why);
      const next = p.at_start ? "start" : "home";
      if (state === "ESTOP") return step(next, false, T.unlockFirst);
      if (state !== "IDLE") return step(next, false, T.run.teleop);
      if (p.start_problem === "calibration") return step(next, false, T.run.calibration);
      if (next === "start" && p.start_problem === "camera") return step(next, false,
        this.status.sim || this.cfg?.sim ? `${T.previewRecorded}: ${T.camNoFrames}` : T.run.camera);
      if (next === "start" && !this.runSecondsOk()) return step(next, false, T.run.badSeconds(...RUN_SECONDS));
      return step(next, this.allowed(RUN_MOVES[next]), why);
    },
    // Called with every status.
    observeRunStep() {
      if (this.status.policy?.state !== "ready") this.runSafe = false;
      const { key, enabled } = this.runStep();
      const changed = this.runKey !== null && key !== this.runKey;
      this.runKey = key;
      if (changed) {
        this.runWaiting = true;
        const change = ++this.runChanges;
        setTimeout(() => { if (change === this.runChanges) this.runWaiting = false; }, MAIN_ACTION_WAIT_MS);
      }
      if (this.runMoveAsk && (this.runMoveAsk !== key || !enabled)) this.runMoveAsk = null;
    },
    runNext(event) {
      if (event?.detail > 1) return; // the second click of a double click
      const { key, enabled } = this.runStep();
      if (!enabled) return;
      if (RUN_MOVES[key] && !this.runSafe) {
        this.runMoveAsk = key;
        return;
      }
      return this.runDo(key);
    },
    confirmRunMove() {
      const key = this.runMoveAsk, now = this.runStep();
      this.runMoveAsk = null;
      if (!key || key !== now.key || !now.enabled) return;
      this.runSafe = true;
      return this.runDo(key);
    },
    async runDo(key) {
      const model = this.runPick;
      if (key === "connect") return this.cmd("connect");
      if (key === "home") return this.cmd("policy_home", { model });
      if (key === "start") {
        return this.cmd("policy_start", { model, seconds: Number(this.runSeconds), look_every_s: Number(this.runLook) });
      }
      if (await this.postModel(`${model}/${key}`)) await this.loadRun();
    },
    async postModel(path, body) {
      if (this.runBusy) return false;
      this.runBusy = true;
      try {
        const r = await panelFetch(`${MODELS_URL}/${path}`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body || {}),
        });
        if (!r.ok) throw new Error(await refusalReason(r));
        return true;
      } catch (e) {
        this.showToast(T.run.refused(e.message));
        return false;
      } finally {
        this.runBusy = false;
      }
    },

    // --- how it went ----------------------------------------------------------------------------
    runAsked() {
      const attempt = this.runPolicy()?.attempt, row = this.runRow();
      return Boolean(this.operator && attempt && row && !row.tries.some((t) => t.id === attempt));
    },
    async noteRun(worked) {
      const attempt = this.runPolicy()?.attempt;
      if (attempt && await this.postModel(`${this.runPick}/try`, { attempt, worked })) await this.loadRun();
    },
    runScore(row) {
      return row?.tries?.length ? T.run.score(row.tries.filter((t) => t.worked).length, row.tries.length) : "";
    },
    runEnded() {
      const p = this.runPolicy();
      if (!p || p.state !== "ready" || this.runLocked()) return "";
      if (p.message) return p.message;
      return p.attempt ? T.run.ended[p.attempt_end]?.(p.attempt_s) || "" : "";
    },
    runTime() {
      const { elapsed_s: now, duration_s: all } = this.job();
      if (this.status.state !== "POLICY" || !all) return null;
      return { share: Math.min(1, (now || 0) / all), text: T.run.time(Math.floor(now || 0), Math.round(all)) };
    },
    async unloadRun() { if (await this.postModel("unload")) await this.loadRun(); },
};
