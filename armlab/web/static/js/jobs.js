"use strict";
// Background jobs: the Activity page, their count in the menu and the actions that start one.

const JOBS_URL = "/api/jobs";
const TARGETS_URL = "/api/targets";
const JOB_ACTIVE = ["queued", "running"];
const JOBS_POLL_MS = 2000; // while the Activity page is open
const JOBS_COUNT_MS = 10000; // elsewhere, and only while one is waiting or running
const JOBS_KEEP_DATA = ["delete_episodes", "import_folder", "import_hub", "merge_datasets"]; // the source is only read

// "2, 5-7" as shown in the panel (from 1) -> [1, 4, 5, 6] (from 0); null when not understood.
function parseEpisodes(text, total) {
  const out = new Set();
  for (const part of String(text).split(",")) {
    const m = /^\s*(\d+)\s*(?:-\s*(\d+)\s*)?$/.exec(part);
    if (!m) return null;
    const from = Number(m[1]);
    const to = m[2] === undefined ? from : Number(m[2]);
    if (!Number.isSafeInteger(from) || !Number.isSafeInteger(to) || from < 1 || to < from || to - from > 1000) return null;
    if (total !== undefined && (!Number.isSafeInteger(total) || total < 1 || to > total)) return null;
    if (out.size + (to - from + 1) > 1000) return null;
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
        await this.observeImportJob?.();
        this.tellFinishedJobs();
        if (this.jobLog) await this.loadJobLog(this.jobLog.id);
      } catch (e) {
        if (mine !== this.jobsLoop) return;
        this.jobsError = true;
      }
      if (mine !== this.jobsLoop) return;
      clearTimeout(this.jobsTimer);
      const wait = this.page === "activity" || (this.datasetAdd && this.importJobActive?.())
        ? JOBS_POLL_MS : this.activeJobs() ? JOBS_COUNT_MS : 0;
      // a hidden tab stops here; tabShown() goes on
      if (wait) this.jobsTimer = setTimeout(() => { if (!document.hidden) this.loadJobs(); }, wait);
    },
    tabShown() {
      this.syncCamera();
      // back from huggingface.co, where the code was approved
      if (!document.hidden && this.paired && this.hubShown()) this.loadHubLogin();
      if (!document.hidden && this.paired && (this.page === "activity" || this.activeJobs())) this.loadJobs();
    },
    activeJobs() { return this.jobs.filter((j) => JOB_ACTIVE.includes(j.state)).length; },
    // A notice for each job that ended while another page was open.
    tellFinishedJobs() {
      const ended = this.jobs.filter((j) => !JOB_ACTIVE.includes(j.state));
      const news = this.jobsTold ? ended.filter((j) => !this.jobsTold.includes(j.id)) : [];
      this.jobsTold = this.jobsTold ? [...this.jobsTold, ...news.map((j) => j.id)] : ended.map((j) => j.id);
      if (!news.length || this.page === "activity") return;
      if (this.page === "datasets") this.loadDatasets(); // it may have changed one of them
      if (this.datasetAdd && news.every((j) => j.id === this.importJobId)) return;
      const text = news.map((j) => T.jobEnded(T.jobNames[j.kind] || T.jobKinds[j.kind] || j.kind,
        T.jobEnds[j.state] || j.state, j.dataset)).join(" \u00b7 ");
      this.showToast(text, { kind: news.every((j) => j.state === "done") ? "success" : "error" });
    },
    jobRows() {
      return this.jobs.map((j) => {
        const running = j.state === "running";
        // finished only when the job says so: a full bar would promise too much
        const fraction = running && Number.isFinite(j.progress)
          ? Math.min(99, Math.max(0, Math.floor(100 * j.progress))) / 100 : null;
        const safe = j.state !== "lost" ? "" : JOBS_KEEP_DATA.includes(j.kind) ? T.jobDataSafe
          : j.kind === "sim_generate" ? T.jobGenerateLost : "";
        const bad = j.state === "failed" || j.state === "lost";
        return {
          id: j.id,
          kind: T.jobKinds[j.kind] || j.kind,
          dataset: j.dataset || T.none,
          from: j.sources?.length ? T.merge.jobFrom(j.sources) : "",
          // an edit gives the dataset a new id, and a merge makes one: only the name leads there
          href: ["delete_episodes", "merge_datasets", "sim_generate"].includes(j.kind) && j.state === "done" ? `#/datasets/${encodeURIComponent(j.dataset)}`
            : j.dataset_id ? `#/datasets/id:${j.dataset_id}` : "",
          group: running ? "running" : j.state === "queued" ? "queued" : "finished",
          state: T.jobStates[j.state] || j.state,
          mark: j.state === "done" ? "\u2713" : bad ? "\u2717" : "",
          bad,
          active: JOB_ACTIVE.includes(j.state),
          running,
          fraction,
          note: running ? [fraction === null ? "" : T.percent(fraction), j.phase].filter(Boolean).join(" \u00b7 ")
            : j.state === "queued" ? (this.recordingActive() ? T.jobAfterRecording : "")
              : [j.message, safe].filter(Boolean).join(" \u00b7 "),
          date: shortDate(j.created_at),
          revision: j.revision || "",
        };
      });
    },
    jobGroups() {
      const rows = this.jobRows();
      return Object.entries(T.jobGroups)
        .map(([key, title]) => ({ key, title, rows: rows.filter((r) => r.group === key) }))
        .filter((group) => group.rows.length);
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
    // Starts a job and shows the Activity page; returns the reason when it was refused.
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
      if (this.selectedDataset()?.id === row.id) location.hash = "#/activity";
      else this.loadJobs(); // for the count in the menu
      return "";
    },
    // The upload form of a dataset: who is logged in, and the suggested repository name.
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
      const mine = ++this.transferAsk;
      try {
        const r = await panelFetch(`${JOBS_URL}/preview`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ kind, dataset: row.name, dataset_id: row.id, params }),
        });
        if (!r.ok) return T.jobRefused(await refusalReason(r));
        const { plan } = await r.json();
        if (mine === this.transferAsk && this.selectedDataset()?.id === row.id) {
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
