"use strict";
// Background jobs: the Jobs page and the actions that start one.

const JOBS_URL = "/api/jobs";
const JOB_ACTIVE = ["queued", "running"];
const JOBS_POLL_MS = 2000;

// "2, 5-7" as shown in the panel (from 1) -> [1, 4, 5, 6] (from 0); null when not understood.
function parseEpisodes(text) {
  const out = new Set();
  for (const part of String(text).split(",")) {
    const m = /^\s*(\d+)\s*(?:-\s*(\d+)\s*)?$/.exec(part);
    if (!m) return null;
    const from = Number(m[1]);
    const to = m[2] === undefined ? from : Number(m[2]);
    if (from < 1 || to < from || to - from > 1000) return null;
    for (let n = from; n <= to; n++) out.add(n - 1);
  }
  return [...out].sort((a, b) => a - b);
}

const jobsMixin = {
    async loadJobs() {
      clearTimeout(this.jobsTimer);
      try {
        const r = await fetch(JOBS_URL);
        if (!r.ok) throw new Error(String(r.status));
        this.jobs = (await r.json()).jobs || [];
        this.jobsError = false;
        if (this.jobLog) await this.loadJobLog(this.jobLog.id);
      } catch (e) {
        this.jobsError = true;
      }
      if (this.page === "jobs") this.jobsTimer = setTimeout(() => this.loadJobs(), JOBS_POLL_MS);
    },
    jobRows() {
      return this.jobs.map((j) => ({
        id: j.id,
        kind: T.jobKinds[j.kind] || j.kind,
        dataset: j.dataset || T.none,
        state: T.jobStates[j.state] || j.state,
        bad: j.state === "failed" || j.state === "lost",
        active: JOB_ACTIVE.includes(j.state),
        note: j.state === "running" ? j.phase || "" : j.message || "",
        date: String(j.created_at || "").slice(0, 16).replace("T", " "),
      }));
    },
    async loadJobLog(id) {
      const r = await fetch(`${JOBS_URL}/${encodeURIComponent(id)}/log`);
      if (r.ok) this.jobLog = { id, text: (await r.json()).log || T.jobNoOutput };
    },
    toggleJobLog(id) {
      if (this.jobLog?.id === id) this.jobLog = null;
      else this.loadJobLog(id);
    },
    async cancelJob(id) {
      await fetch(`${JOBS_URL}/${encodeURIComponent(id)}/cancel`, { method: "POST" });
      await this.loadJobs();
    },
    // Starts a job and shows the Jobs page; returns the reason when it was refused.
    async submitJob(kind, dataset, params) {
      try {
        const r = await fetch(JOBS_URL, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ kind, dataset, params }),
        });
        if (!r.ok) return (await r.json()).error || String(r.status);
      } catch (e) {
        return e.message;
      }
      location.hash = "#/jobs";
      return "";
    },
    async deleteEpisodes(name) {
      const episodes = parseEpisodes(this.episodesToDelete);
      if (!episodes) {
        this.deleteError = T.episodesBad;
        return;
      }
      const why = await this.submitJob("delete_episodes", name, { episodes });
      this.deleteError = why ? T.jobRefused(why) : "";
      if (!why) this.episodesToDelete = "";
    },
};
