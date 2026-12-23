"use strict";
// Merge datasets: choose them, see whether they fit together, name the new one. The agent checks
// again when the job runs, so what is shown here never decides anything.

const MERGE_CHECK_URL = "/api/datasets/merge/check";
const MERGE_WAIT_MS = 400; // several boxes ticked in a row are one check
const MERGE_SOURCES = ["real", "sim"];

const mergeMixin = {
    datasetMerge: false,
    mergeQuery: "",
    mergeChosen: [], // dataset ids, in the order of the new dataset
    mergeAsked: [], // ids of those that do not say where they were recorded
    mergeSources: {}, // id -> what the user said
    mergePlan: null,
    mergeChecking: false,
    mergeError: "",
    mergeAsk: 0, // generation: an answer about an earlier choice is dropped
    mergeTimer: null,
    mergeName: "",
    mergeSubmitting: false,
    mergeStartError: "",

    openDatasetMerge() {
      if (this.operator) location.hash = "#/datasets/merge";
    },
    enterDatasetMerge() {
      this.resetMerge();
      this.datasetMerge = true;
    },
    leaveDatasetMerge() {
      if (!this.datasetMerge) return;
      this.datasetMerge = false;
      this.resetMerge();
    },
    resetMerge() {
      this.mergeQuery = this.mergeName = "";
      this.mergeChosen = [];
      this.mergeAsked = [];
      this.mergeSources = {};
      this.forgetMergePlan();
    },
    forgetMergePlan() {
      this.mergeAsk++;
      clearTimeout(this.mergeTimer);
      this.mergePlan = null;
      this.mergeChecking = false;
      this.mergeError = "";
      this.mergeStartError = "";
    },

    // --- choosing ---
    mergeRows() {
      const words = this.mergeQuery.trim().toLowerCase();
      return this.datasetRows().map((d) => ({ ...d, chosen: this.mergeChosen.includes(d.id), why: this.blockedWhy(d) }))
        .filter((d) => d.chosen || !words || d.search.includes(words));
    },
    toggleMerge(id) {
      const row = this.datasetRows().find((d) => d.id === id);
      if (!this.operator || this.mergeSubmitting || !row) return;
      if (this.mergeChosen.includes(id)) this.mergeChosen = this.mergeChosen.filter((other) => other !== id);
      else if (!this.blockedWhy(row)) this.mergeChosen = [...this.mergeChosen, id];
      else return;
      this.mergeChoiceChanged();
    },
    mergeChoiceChanged() {
      this.mergeAsked = [];
      this.mergeSources = {};
      this.checkMergeAgain();
    },
    // After the list was loaded: what is gone, or can no longer be used, is not merged.
    refreshMerge() {
      if (!this.datasetMerge || this.mergeSubmitting) return;
      const usable = this.datasetRows().filter((d) => !this.blockedWhy(d)).map((d) => d.id);
      const left = this.mergeChosen.filter((id) => usable.includes(id));
      if (left.length === this.mergeChosen.length) return;
      this.mergeChosen = left;
      this.mergeChoiceChanged();
    },
    mergeQuestions() {
      const rows = this.datasetRows();
      return this.mergeAsked.map((id) => rows.find((d) => d.id === id)).filter(Boolean).map((d) => ({
        id: d.id, text: T.merge.where(d.name), path: d.twin ? d.path : "", source: this.mergeSources[d.id] || "" }));
    },
    setMergeSource(id, source) {
      if (!this.operator || this.mergeSubmitting || !MERGE_SOURCES.includes(source)) return;
      this.mergeSources = { ...this.mergeSources, [id]: source };
      this.checkMergeAgain();
    },

    // --- checking ---
    mergeRequest() {
      const rows = this.datasetRows();
      return this.mergeChosen.map((id) => rows.find((d) => d.id === id)).filter(Boolean).map((d) => ({
        name: d.name, dataset_id: d.id, ...(this.mergeSources[d.id] ? { source: this.mergeSources[d.id] } : {}) }));
    },
    checkMergeAgain() {
      this.forgetMergePlan();
      if (this.mergeChosen.length < 2 || !this.operator) return;
      this.mergeChecking = true;
      const mine = this.mergeAsk;
      this.mergeTimer = setTimeout(() => this.checkMerge(mine), MERGE_WAIT_MS);
    },
    async checkMerge(mine) {
      if (mine !== this.mergeAsk) return;
      let plan = null, error = "";
      try {
        const r = await panelFetch(MERGE_CHECK_URL, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ datasets: this.mergeRequest() }),
        });
        if (r.ok) plan = (await r.json()).plan;
        else error = await refusalReason(r);
      } catch (e) {
        error = T.netError;
      }
      if (mine !== this.mergeAsk) return;
      this.mergeChecking = false;
      this.mergePlan = plan;
      this.mergeError = error;
      // a question that was answered stays, so that the answer can be changed
      if (plan) this.mergeAsked = this.mergeChosen.filter((id) => plan.ask.includes(id) || this.mergeSources[id]);
    },
    mergeFindings() {
      const p = this.mergePlan;
      if (!p) return [];
      return [...[...p.blockers, ...p.problems].map((text) => ({ mark: "\u2717", tone: "bad", text })),
        ...p.warnings.map((text) => ({ mark: "!", tone: "late", text }))];
    },
    mergeStatus() {
      if (this.mergeChecking) return T.importChecking;
      const p = this.mergePlan;
      if (!p) return "";
      return p.blockers.length ? T.merge.blocked : [T.merge.fits(p.episodes, p.frames), p.summary].filter(Boolean).join(" ");
    },

    // --- starting ---
    mergeNameError() {
      const name = this.mergeName.trim();
      if (!name) return "";
      if (!DATASET_RE.test(name)) return T.datasetBad;
      return this.datasets.some((d) => d.name === name && d.root_kind === "write") ? T.datasetExists : "";
    },
    mergeWhy() {
      if (!this.operator) return T.viewOnlyWhy;
      if (this.mergeChosen.length < 2) return T.merge.choose;
      if (this.mergeChecking) return T.importChecking;
      if (!this.mergePlan) return T.merge.unchecked;
      if (this.mergePlan.blockers.length) return T.merge.blocked;
      if (this.mergeQuestions().some((q) => !q.source)) return T.merge.answer;
      if (!this.mergePlan.ok) return this.mergePlan.problems[0] || T.merge.blocked;
      return this.mergeNameError() || (this.mergeName.trim() ? "" : T.merge.needName);
    },
    mergeCanStart() { return !this.mergeSubmitting && !this.mergeWhy(); },
    async startMerge(event) {
      if (event?.detail > 1 || !this.mergeCanStart()) return;
      this.mergeSubmitting = true;
      this.mergeStartError = "";
      try {
        const r = await panelFetch(JOBS_URL, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ kind: "merge_datasets", dataset: this.mergeName.trim(),
            params: { datasets: this.mergeRequest() } }),
        });
        if (r.ok) location.hash = "#/activity";
        else this.mergeStartError = await refusalReason(r);
      } catch (e) {
        this.mergeStartError = T.netError;
      } finally {
        this.mergeSubmitting = false;
      }
    },
};
