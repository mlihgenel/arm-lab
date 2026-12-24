"use strict";
// Replay a recorded episode on the simulated arm: chosen on the dataset's page, played on the page
// that drives the arm. Only `replay_home` and `replay_start` move it.

const REPLAY_MOVES = { home: "replay_home", start: "replay_start" };

const replayMixin = {
    replayEpisode: "1",
    replayBusy: false,
    replayKey: null, // the step of the last status
    replayWaiting: false, // it just changed: a second click was meant for the old one
    replayChanges: 0,

    // --- on the dataset's page ------------------------------------------------------------------
    replayEpisodes(d) {
      return Array.from({ length: Number(d.episodes) || 0 }, (_, i) => i + 1);
    },
    replayWhy(d) {
      if (this.blockedWhy(d)) return this.blockedWhy(d);
      if (!this.replayEpisodes(d).length) return T.replay.empty;
      if (!this.isSimMode() && !this.cfg?.mock) return T.replay.simOnly;
      if (RECORD_STATES.includes(this.status.state)) return T.run.recording;
      if (MOVING_STATES.includes(this.status.state)) return T.recordBusy.PARKING;
      return this.operator ? "" : T.viewOnlyWhy;
    },
    replayNote(d) {
      const note = d.sim ? T.replay.simNote : d.bySource?.sim ? T.replay.mixedNote : T.replay.realNote;
      return sceneText(note, d.simScene);
    },
    async loadReplay(d) {
      if (this.replayWhy(d)) return;
      const n = Number(this.replayEpisode);
      const episode = this.replayEpisodes(d).includes(n) ? n - 1 : 0;
      if (await this.postReplay("load", { dataset: d.name, dataset_id: d.id, episode })) {
        location.hash = this.drivingHash();
      }
    },
    drivingHash() { return this.isSimMode() ? "#/simulation" : "#/control"; },
    async postReplay(path, body) {
      if (this.replayBusy) return false;
      this.replayBusy = true;
      try {
        const r = await panelFetch(`/api/replay/${path}`, {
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
        this.replayBusy = false;
      }
    },

    // --- beside the arm controls ----------------------------------------------------------------
    replayTitle() {
      const r = this.status.replay;
      return r?.id ? T.replay.title(r.dataset, r.episode + 1) : "";
    },
    replayNotes() {
      const { notes, scene } = this.status.replay || {};
      return (notes || []).map((key) => {
        if (key === "scene" && scene && scene !== (this.status.sim_scene || "cube")) return T.replay.notes.otherScene(scene);
        return this.inScene(T.replay.notes[key] || key);
      });
    },
    // {key, label, enabled, why}: `why` says what is in the way.
    replayStep() {
      const step = (key, enabled, why = "") => ({
        key, why, label: this.inScene(T.replay.steps[key]), enabled: Boolean(enabled) && !this.replayWaiting && !this.replayBusy,
      });
      const { state } = this.status, why = this.operator ? "" : T.viewOnlyWhy;
      if (state === "REPLAY") return step(this.phase() === "placing" ? "placing" : "playing", false);
      if (state === "PARKING") return step("moving", false);
      if (state === "CONNECTING") return step("connecting", false);
      if (NOT_CONNECTED.includes(state)) return step("connect", this.allowed("connect"), why);
      const next = this.status.replay?.at_start ? "start" : "home";
      if (state === "ESTOP") return step(next, false, T.unlockFirst);
      if (RECORD_STATES.includes(state)) return step(next, false, T.run.recording);
      if (state !== "IDLE") return step(next, false, state === "TELEOP" ? T.run.teleop : T.recordBusy[state]);
      return step(next, this.allowed(REPLAY_MOVES[next]), why);
    },
    // Called with every status.
    observeReplayStep() {
      const { key } = this.replayStep();
      const changed = this.replayKey !== null && key !== this.replayKey;
      this.replayKey = key;
      if (!changed) return;
      this.replayWaiting = true;
      const change = ++this.replayChanges;
      setTimeout(() => { if (change === this.replayChanges) this.replayWaiting = false; }, MAIN_ACTION_WAIT_MS);
    },
    replayNext(event) {
      if (event?.detail > 1) return; // the second click of a double click
      const { key, enabled } = this.replayStep();
      if (!enabled) return;
      if (key === "connect") return this.cmd("connect");
      return this.cmd(REPLAY_MOVES[key], { replay: this.status.replay.id });
    },
    replayTime() {
      const { elapsed_s: now, duration_s: all } = this.job();
      if (this.status.state !== "REPLAY" || !all) return null;
      return { share: Math.min(1, (now || 0) / all), text: T.run.time(Math.floor(now || 0), Math.round(all)) };
    },
    replayEnded() {
      const r = this.status.replay;
      if (!r?.ended || MOVING_STATES.includes(this.status.state)) return "";
      return r.message || T.replay.ended[r.ended] || "";
    },
};
