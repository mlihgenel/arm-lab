"use strict";
// Background jobs: the Jobs page and the actions that start one.

const JOBS_URL = "/api/jobs";
const HUB_URL = "/api/hub";
const TARGETS_URL = "/api/targets";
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

// Why a request was refused: the reply's `error`/`detail`, else the HTTP status.
async function refusalReason(r) {
  return (await refusal(r)).why;
}

// The reason, and whether what was approved has changed and needs another look (`review`).
async function refusal(r) {
  try {
    const body = await r.json();
    const why = body.error || body.detail;
    if (typeof why === "string" && why) return { why, review: body.review === true };
  } catch (e) { /* no JSON body */ }
  return { why: `HTTP ${r.status}`, review: false };
}

const jobsMixin = {
    hubAccount: null,
    hubBusy: false,
    hubError: "",
    async loadHubAccount(refresh = false) {
      if (this.hubBusy) return;
      this.hubBusy = true;
      this.hubError = "";
      try {
        const r = await panelFetch(HUB_URL + (refresh ? "?refresh=1" : ""));
        if (!r.ok) throw new Error();
        this.hubAccount = await r.json();
      } catch {
        this.hubAccount = null;
        this.hubError = T.hubStates.unreachable;
      } finally {
        this.hubBusy = false;
      }
    },
    async loadJobs() {
      // One polling loop at a time: a second call (page revisit, cancel) joins the running one.
      clearTimeout(this.jobsTimer);
      const mine = ++this.jobsLoop;
      try {
        const r = await panelFetch(JOBS_URL);
        if (!r.ok) throw new Error(String(r.status));
        const jobs = (await r.json()).jobs || [];
        if (mine !== this.jobsLoop) return; // a newer load took over
        this.jobs = jobs;
        this.jobsError = false;
        if (this.jobLog) await this.loadJobLog(this.jobLog.id);
      } catch (e) {
        if (mine !== this.jobsLoop) return;
        this.jobsError = true;
      }
      if (mine !== this.jobsLoop) return;
      clearTimeout(this.jobsTimer);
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
        date: shortDate(j.created_at),
        revision: j.revision || "",
      }));
    },
    async loadJobLog(id) {
      const mine = ++this.jobLogRequest;
      try {
        const r = await panelFetch(`${JOBS_URL}/${encodeURIComponent(id)}/log`);
        if (!r.ok) throw new Error(await refusalReason(r));
        const text = (await r.json()).log || T.jobNoOutput;
        if (mine !== this.jobLogRequest || this.jobLog?.id !== id) return;
        delete this.jobLogErrors[id];
        this.jobLog = { id, text };
      } catch (e) {
        if (mine === this.jobLogRequest && this.jobLog?.id === id) this.jobLogErrors[id] = T.jobLogFailed(e.message);
      }
    },
    toggleJobLog(id) {
      delete this.jobLogErrors[id];
      if (this.jobLog?.id === id) {
        this.jobLogRequest++;
        this.jobLog = null;
      } else {
        this.jobLog = { id, text: "" };
        return this.loadJobLog(id);
      }
    },
    async cancelJob(id) {
      delete this.jobActionErrors[id];
      try {
        const r = await panelFetch(`${JOBS_URL}/${encodeURIComponent(id)}/cancel`, { method: "POST" });
        if (!r.ok) this.jobActionErrors[id] = T.jobCancelRefused(await refusalReason(r));
      } catch (e) {
        this.jobActionErrors[id] = T.jobCancelRefused(T.netError);
      }
      await this.loadJobs();
    },
    // Starts a job and shows the Jobs page; returns the reason when it was refused.
    async submitJob(kind, row, params, onConflict) {
      try {
        const r = await panelFetch(JOBS_URL, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ kind, dataset: row.name, dataset_id: row.id, params }),
        });
        if (!r.ok) {
          const { why, review } = await refusal(r);
          return review && onConflict ? await onConflict() : why;
        }
      } catch (e) {
        return e.message;
      }
      if (this.selectedDataset()?.id === row.id) location.hash = "#/jobs";
      return "";
    },
    // The upload form of the drawer: who is logged in, and the suggested repository name.
    async prepareUpload({ name, id }) {
      this.transferReview = null;
      this.setDatasetError(id, "upload", "");
      this.upload = { name, id, repo_id: "", private: true, reason: "" };
      try {
        const who = await (await panelFetch(HUB_URL)).json();
        if (this.upload?.id !== id) return;
        if (who.user) this.upload.repo_id = `${who.user}/${name.split("/").pop()}`;
        else this.upload.reason = who.reason || "";
      } catch (e) {
        if (this.upload?.id === id) this.upload.reason = e.message;
      }
    },
    async startUpload() {
      const u = this.upload;
      if (this.transferChecking || !u || u.id !== this.selectedDataset()?.id || !u.repo_id) return;
      this.setDatasetError(u.id, "upload", "");
      const why = await this.reviewTransfer("hub_push", u, { repo_id: u.repo_id.trim(), private: u.private });
      this.setDatasetError(u.id, "upload", why);
    },
    async loadTargets() {
      try {
        const r = await panelFetch(TARGETS_URL);
        if (r.ok) this.targets = (await r.json()).targets || [];
      } catch (e) { /* the form stays hidden */ }
      if (!this.targets.some((t) => t.name === this.sendTarget)) this.sendTarget = this.targets[0]?.name || "";
    },
    async sendToTarget(row) {
      if (this.transferChecking) return;
      this.setDatasetError(row.id, "send", "");
      const why = await this.reviewTransfer("ssh_send", row, { target: this.sendTarget });
      this.setDatasetError(row.id, "send", why);
    },
    async reviewTransfer(kind, row, params) {
      if (this.transferChecking) return "";
      this.transferReview = null;
      this.transferChecking = true;
      try {
        const r = await panelFetch(`${JOBS_URL}/preview`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ kind, dataset: row.name, dataset_id: row.id, params }),
        });
        if (!r.ok) return T.jobRefused(await refusalReason(r));
        const { plan } = await r.json();
        if (this.selectedDataset()?.id === row.id) {
          this.transferReview = { kind, row, params, plan };
        }
      } catch (e) {
        return T.jobRefused(e.message);
      } finally {
        this.transferChecking = false;
      }
      return "";
    },
    async approveTransfer() {
      const review = this.transferReview;
      if (!this.operator || this.transferChecking || !review ||
          review.row.id !== this.selectedDataset()?.id) return;
      this.transferReview = null;
      this.transferChecking = true;
      const { kind, row, params, plan } = review;
      const action = kind === "hub_push" ? "upload" : "send";
      this.setDatasetError(row.id, action, "");
      try {
        const refresh = async () => {
          if (this.selectedDataset()?.id !== row.id) return "";
          this.transferChecking = false;
          const error = await this.reviewTransfer(kind, row, params);
          return error || T.reviewAgain;
        };
        const why = await this.submitJob(kind, row, { ...params, approval: plan.approval },
          kind === "hub_push" ? refresh : null);
        this.setDatasetError(row.id, action, why ? T.jobRefused(why) : "");
      } finally {
        this.transferChecking = false;
      }
    },
    async deleteEpisodes(row) {
      const text = this.episodesToDelete;
      const episodes = parseEpisodes(text);
      this.setDatasetError(row.id, "episodes", "");
      if (!episodes) {
        this.setDatasetError(row.id, "episodes", T.episodesBad);
        return;
      }
      const why = await this.submitJob("delete_episodes", row, { episodes });
      if (this.selectedDataset()?.id !== row.id || this.episodesToDelete === text) {
        this.setDatasetError(row.id, "episodes", why ? T.jobRefused(why) : "");
        if (!why && this.selectedDataset()?.id === row.id) this.episodesToDelete = "";
      }
    },
};
