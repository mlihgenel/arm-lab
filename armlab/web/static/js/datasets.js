"use strict";
// The dataset list.

const datasetsMixin = {
    // --- datasets ---------------------------------------------------------------------------
    async loadDatasets() {
      const request = ++this.datasetsRequest;
      try {
        const r = await fetch(DATASETS_URL);
        if (!r.ok) throw new Error(String(r.status));
        const m = await r.json();
        if (request !== this.datasetsRequest) return;
        this.datasets = Array.isArray(m.datasets) ? m.datasets : [];
        this.datasetsError = false;
      } catch (e) {
        if (request !== this.datasetsRequest) return;
        this.datasetsError = true;
      }
      this.datasetsLoaded = true;
    },
    datasetRows() {
      const datasets = this.datasets;
      return memoized(datasets, "datasetRows", () => datasets.map((d) => ({
        key: `${d.root_kind}/${d.path || d.name}`,
        name: d.name,
        path: d.path || "",
        episodes: d.episodes ?? T.none,
        frames: d.frames ?? T.none,
        fps: d.fps ?? T.none,
        cameras: (d.cameras || []).join(", ") || T.none,
        task: d.task || T.none,
        recordingState: T.datasetStates[d.recording_status] || "",
        incomplete: ["incomplete", "invalid"].includes(d.recording_status),
        problems: (d.problems || []).join(" · "),
        timing: d.timing_problems ? T.timingProblems(d.timing_problems) : "",
        calib: d.calibration_ok === true ? T.calibSame
          : d.calibration_ok === false ? T.calibOther : T.none,
        calibBad: d.calibration_ok === false,
        date: d.created_at ? String(d.created_at).slice(0, 16).replace("T", " ") : T.none,
        root: T.rootKinds[d.root_kind] || d.root_kind || T.none,
      })));
    },
};
