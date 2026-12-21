"use strict";
// The dataset list.

const datasetsMixin = {
    // --- datasets ---------------------------------------------------------------------------
    hubPending: {},
    async checkHub(row) {
      if (!this.operator || this.hubPending[row.id]) return;
      this.hubPending[row.id] = true;
      this.setDatasetError(row.id, "hub", "");
      try {
        const url = DATASETS_URL + "/" + row.name.split("/").map(encodeURIComponent).join("/");
        const r = await panelFetch(url + "/hub-check?dataset_id=" + encodeURIComponent(row.id), { method: "POST" });
        if (!r.ok) throw new Error(await refusalReason(r));
        const check = await r.json();
        this.datasets = this.datasets.map(d => d.dataset_id === row.id ? { ...d, hub_state: check } : d);
      } catch (e) {
        this.datasets = this.datasets.map(d => d.dataset_id === row.id ? { ...d, hub_state: null } : d);
        this.setDatasetError(row.id, "hub", T.remoteStates.unreachable);
      } finally {
        delete this.hubPending[row.id];
      }
    },
    async loadDatasets() {
      const request = ++this.datasetsRequest;
      try {
        const r = await panelFetch(DATASETS_URL);
        if (!r.ok) throw new Error(String(r.status));
        const m = await r.json();
        if (request !== this.datasetsRequest) return;
        this.datasets = Array.isArray(m.datasets) ? m.datasets : [];
        this.datasetsError = false;
      } catch (e) {
        if (request !== this.datasetsRequest) return;
        this.datasetsError = true;
      }
      if (!this.datasetsError) {
        this.datasetsLoaded = true;
        this.pinDataset();
        if (this.selected?.startsWith("id:") && !this.selectedDataset()) this.closeDataset();
      }
    },
    continueRecording(row) {
      if (!row.canContinue) return;
      this.form.dataset = row.name;
      if (row.task !== T.none) this.form.task = row.task;
      this.form.append = true;
      this.form.dataset_id = row.id;
      location.hash = "#/record";
    },
    datasetError(id, action) { return this.datasetErrors[id]?.[action] || ""; },
    datasetRowError(id) { return Object.entries(this.datasetErrors[id] || {}).filter(([key]) => key !== "hub").map(([, text]) => text).join(" · "); },
    setDatasetError(id, action, text) {
      if (text) {
        if (!this.datasetErrors[id]) this.datasetErrors[id] = {};
        this.datasetErrors[id][action] = text;
      } else if (this.datasetErrors[id]) {
        delete this.datasetErrors[id][action];
        if (!Object.keys(this.datasetErrors[id]).length) delete this.datasetErrors[id];
      }
    },
    async deleteDataset(row) {
      this.deleteConfirm = null;
      this.setDatasetError(row.id, "delete", "");
      let why = "";
      try {
        const r = await panelFetch(`${DATASETS_URL}/${encodeURIComponent(row.name)}/delete?dataset_id=${encodeURIComponent(row.id)}`, { method: "POST" });
        if (!r.ok) why = await refusalReason(r);
      } catch (e) {
        why = e.message;
      }
      if (why) {
        this.setDatasetError(row.id, "delete", T.deleteFailed(why));
      } else {
        this.setDatasetError(row.id, "delete", "");
        if (this.selectedDataset()?.id === row.id) this.closeDataset();
      }
      await this.loadDatasets();
    },
    datasetRows() {
      const datasets = this.datasets;
      return memoized(datasets, "datasetRows", () => datasets.map((d) => ({
        key: d.dataset_id,
        id: d.dataset_id,
        name: d.name,
        path: d.path || "",
        episodes: d.episodes ?? T.none,
        frames: d.frames ?? T.none,
        fps: d.fps ?? T.none,
        cameras: (d.cameras || []).join(", ") || T.none,
        task: d.task || T.none,
        recordingState: T.datasetStates[d.recording_status] || "",
        writable: d.root_kind === "write",
        hub: d.hub || "",
        revisionStatus: T.revisionStates[d.revision_status] || T.revisionStates.unverified,
        hubCheck: d.hub_state ? T.remoteStates[d.hub_state.state] + " · " + d.hub_state.checked_at.replace("T", " ") : "",
        // sending only reads: older and read-only datasets too (the job checks them first)
        canSend: !d.linked && !["in_progress", "incomplete", "invalid"].includes(d.recording_status),
        // the agent checks the rest (frame rate, calibration, cameras) when recording starts
        canContinue: !d.linked && !d.name.includes("/") && d.root_kind === "write" && ["complete", "repaired"].includes(d.recording_status),
        canDelete: !d.linked && d.root_kind === "write" && d.recording_status !== "in_progress" && !d.name.includes("/"),
        incomplete: ["incomplete", "invalid"].includes(d.recording_status),
        problems: (d.problems || []).join(" · "),
        timing: d.timing_problems ? T.timingProblems(d.timing_problems) : "",
        calib: d.calibration_ok === true ? T.calibSame
          : d.calibration_ok === false ? T.calibOther : T.none,
        calibBad: d.calibration_ok === false,
        date: d.created_at ? shortDate(d.created_at) : T.none,
        root: T.rootKinds[d.root_kind] || d.root_kind || T.none,
      })));
    },
};
