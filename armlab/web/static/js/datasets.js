"use strict";
// The Datasets page: the list, and the page of one dataset with its tabs.

const DATASET_FILTERS = ["all", "ready", "local", "attention"];

const canEdit = (d) => !d.linked && !d.name.includes("/") && d.root_kind === "write" &&
  ["complete", "repaired"].includes(d.recording_status);

// "3 min 20 s"; the sign for unknown when the frames or their rate are.
function lengthText(frames, fps) {
  if (!Number.isFinite(frames) || !(fps > 0)) return T.none;
  const seconds = Math.round(frames / fps);
  const [h, min, s] = [Math.floor(seconds / 3600), Math.floor(seconds / 60) % 60, seconds % 60];
  const parts = h ? [[h, "h"], [min, "min"]] : [[min, "min"], [s, "s"]];
  return parts.filter(([n]) => n).map(([n, unit]) => `${n} ${unit}`).join(" ") || "0 s";
}

// "Today", "22 Dec", "22 Dec 2025"
function dayText(iso) {
  const day = new Date(iso || NaN), now = new Date();
  if (Number.isNaN(day.getTime())) return T.none;
  if (day.toDateString() === now.toDateString()) return T.today;
  const year = day.getFullYear() === now.getFullYear() ? undefined : "numeric";
  return day.toLocaleDateString("en-GB", { day: "numeric", month: "short", year });
}

// The one label of a dataset. What stops its use comes first.
function datasetStatus(d) {
  const is = (key, tone, label = T.datasetLabels[key]) => ({ key, tone, label });
  if (d.recording_status === "in_progress") return is("open", "busy");
  if (d.linked) return is("linked", "warn");
  if (d.recording_status === "incomplete") return is("incomplete", "warn");
  if (d.recording_status === "invalid") return is("invalid", "bad");
  if (d.timing_problems) return is("timing", "warn", T.timingProblems(d.timing_problems));
  if (d.warnings?.length) return is("motion", "warn", T.motionWarnings(d.warnings.length));
  if (d.revision_status === "local_changes") return is("changed", "soft");
  if (d.revision_status === "uploaded") return is("uploaded", "ok");
  return d.hub_revision ? is("unverified", "") : is("local", "");
}

// The episodes with a timing problem, each with what was measured. Empty when the agent does not
// tell all of them.
function timingEpisodes(d) {
  const list = d.timing_episodes || [];
  if (list.length !== d.timing_problems) return [];
  return list.map((e) => ({ index: e.index, text: T.timingEpisode(e) }));
}

function timingText(d, episodes) {
  if (!d.timing_problems) return "";
  if (!episodes.length) return T.timingProblems(d.timing_problems);
  if (episodes.length === 1) return episodes[0].text;
  return `${T.timingProblems(episodes.length)}: ${episodesText(episodes.map((e) => e.index))}`;
}

// [1, 4, 5, 6] (from 0) -> "2, 5-7" (from 1), what parseEpisodes reads back
function episodesText(episodes) {
  const runs = [];
  for (const n of episodes) {
    const last = runs.at(-1);
    if (last && last[1] === n - 1) last[1] = n;
    else runs.push([n, n]);
  }
  return runs.map(([a, b]) => (a === b ? `${a + 1}` : `${a + 1}${b - a > 1 ? "-" : ", "}${b + 1}`)).join(", ");
}

// The files of a transfer preview, with what happens to each one.
function transferFiles(plan) {
  const replaced = new Set(plan.replace);
  return plan.files.map((name) => ({ name, note: replaced.has(name) ? T.fileReplaced : T.fileNew }));
}

const datasetsMixin = {
    // --- datasets ---------------------------------------------------------------------------
    hubPending: {},
    revisionCopy: null, // {key, ok} of the commit ID copied last
    async copyRevision(key, revision) {
      let ok = true;
      try {
        await navigator.clipboard.writeText(revision);
      } catch (e) {
        ok = false; // browsers offer the clipboard only on localhost or https
      }
      this.revisionCopy = { key, ok };
      if (ok) setTimeout(() => { if (this.revisionCopy?.key === key) this.revisionCopy = null; }, 2000);
    },
    copyLabel(key) {
      if (this.revisionCopy?.key !== key) return T.copy;
      return this.revisionCopy.ok ? T.copied : T.copyFailed;
    },
    // Short, unless copying failed: then the whole ID, to select by hand.
    revisionText(key, revision) {
      return this.revisionCopy?.key === key && !this.revisionCopy.ok ? revision : revision.slice(0, 7);
    },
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
      let open = null;
      try {
        const r = await panelFetch(DATASETS_URL);
        if (!r.ok) throw new Error(String(r.status));
        const m = await r.json();
        if (request !== this.datasetsRequest) return;
        open = this.selectedDataset();
        this.datasets = Array.isArray(m.datasets) ? m.datasets : [];
        this.datasetsError = false;
        this.datasetsAt = new Date().toLocaleTimeString("en-GB").slice(0, 5);
      } catch (e) {
        if (request !== this.datasetsRequest) return;
        this.datasetsError = true;
      }
      if (!this.datasetsError) {
        this.datasetsLoaded = true;
        this.pinDataset();
        this.refreshMerge();
        if (this.selected?.startsWith("id:") && !this.selectedDataset()) {
          // an edit writes a new folder in the place of the old one
          this.datasetGone(this.datasets.some((d) => d.path === open?.path) ? T.datasetChanged : T.datasetGone);
        }
      }
    },
    datasetGone(text = T.datasetGone) {
      this.showToast(text);
      this.closeDataset();
    },

    // --- the list ---
    shownDatasets() {
      const words = this.datasetQuery.trim().toLowerCase();
      return this.datasetRows().filter((d) => (this.datasetFilter === "all" || d.group === this.datasetFilter) &&
        (!words || d.search.includes(words)));
    },
    datasetFilters() {
      const rows = this.datasetRows();
      return DATASET_FILTERS.map((key) => ({ key, label: T.datasetFilters[key],
        count: key === "all" ? rows.length : rows.filter((d) => d.group === key).length }));
    },
    clearDatasetFilter() {
      this.datasetQuery = "";
      this.datasetFilter = "all";
      document.querySelector("#dataset-search")?.focus(); // the button goes away
    },
    datasetTotals() {
      const rows = this.shownDatasets();
      return T.datasetTotals(rows.length, this.datasets.length,
        rows.reduce((n, d) => n + (Number(d.episodes) || 0), 0));
    },
    // Back in the list: the keyboard goes on from the row that was open.
    focusRow() {
      const id = this.datasetBack;
      this.datasetBack = null;
      if (!id) return;
      this.$nextTick(() => {
        const row = document.querySelector(`a[href="#/datasets/id:${id}"]`);
        this.focusIfLost(row && isShown(row) ? row : document.querySelector(".pagetitle"));
      });
    },

    // --- one dataset ---
    openDatasetTab(tab) {
      this.datasetTab = tab;
      this.dropDatasetDrafts();
      const row = this.selectedDataset();
      // what was typed stays; a login that was missing is asked for again
      if (tab === "upload" && row?.canSend && (this.upload?.id !== row.id || this.upload.reason)) this.prepareUpload(row);
    },
    // What was not approved ends with the view that showed it, also a preview still on its way.
    dropDatasetDrafts() {
      this.transferAsk++;
      this.transferReview = null;
      this.deleteConfirm = null;
      this.episodesToDelete = "";
    },
    blockedWhy(d) {
      if (d.status.key === "open") return T.whyOpenSession;
      if (d.linked) return d.problems;
      if (d.status.key === "incomplete") return T.whyIncomplete(d.name);
      return d.status.key === "invalid" ? T.whyInvalid(d.name) : "";
    },
    // The next step. Names only: Alpine calls any function that a template expression gives.
    datasetAction(d) {
      const command = d.revision ? "train" : "upload";
      return { command, label: T.datasetActions[command],
        why: this.blockedWhy(d) || (this.operator ? "" : T.viewOnlyWhy) };
    },
    runDatasetAction(d) {
      const { command, why } = this.datasetAction(d);
      if (why) return;
      if (command === "train") location.hash = `#/training/new/dataset/${d.id}`;
      else this.openDatasetTab("upload");
    },
    editWhy(d) {
      if (d.canEdit) return this.operator ? "" : T.viewOnlyWhy;
      return this.blockedWhy(d) || (d.own ? T.whyUnchecked : T.whyNotOwn);
    },
    removeWhy(d) {
      if (d.canDelete) return this.operator ? "" : T.viewOnlyWhy;
      return d.status.key === "open" ? T.whyOpenSession : d.linked ? d.problems || T.whyNotOwn : T.whyNotOwn;
    },
    // What is known of its quality; what nobody measured has no tick.
    datasetChecks(d) {
      const good = (text, note = "") => ({ mark: "\u2713", tone: "good", text, note });
      const warn = (text, note = "") => ({ mark: "!", tone: "late", text, note });
      const bad = (text, note = "") => ({ mark: "\u2717", tone: "bad", text, note });
      const open = (text, note = "") => ({ mark: "\u2013", tone: "dim", text, note });
      const list = [];
      if (d.linked) list.push(bad(d.problems));
      const state = d.recordingStatus;
      if (state === "complete") list.push(good(d.imported ? T.checkAdded : T.checkComplete));
      else if (state === "repaired") list.push(good(T.checkRepaired, T.checkRepairedNote));
      else if (state === "in_progress") list.push(open(T.datasetLabels.open, T.whyOpenSession));
      else if (state === "incomplete") list.push(bad(T.datasetLabels.incomplete, T.whyIncomplete(d.name)));
      else if (state === "invalid") list.push(bad(T.datasetLabels.invalid, [d.linked ? "" : d.problems, T.whyInvalid(d.name)].filter(Boolean).join(" \u00b7 ")));
      else list.push(open(T.checkNone));
      if (d.timing) list.push(warn(d.timing, T.checkTimingNote));
      for (const warning of d.warnings || []) list.push(warn(warning, T.motionWarningNote));
      if (!state || d.imported) return list; // recorded elsewhere: the rest was not measured
      if (!d.timing && state !== "in_progress") list.push(good(T.checkTiming));
      if (d.calibration === true) list.push(good(T.checkCalibSame));
      else if (d.calibration === false) list.push(warn(T.checkCalibOther, T.checkCalibOtherNote));
      else list.push(open(T.checkCalibNone, T.checkCalibNoneNote));
      return list;
    },
    datasetDetails(d) {
      const from = d.imported;
      const when = typeof from?.at === "string" ? `, ${shortDate(from.at)}` : "";
      const origin = from?.source === "hub"
        ? `${T.hubTitle}: ${from.repo_id || T.none}${from.revision ? ` (${String(from.revision).slice(0, 7)})` : ""}`
        : T.addedFolder;
      return [
        { label: T.colTask, value: d.task },
        { label: T.colDate, value: d.date },
        { label: T.device, value: this.cfg?.name || T.none },
        ...(d.sim ? [{ label: T.recordedWith, value: d.simScene ? T.simArmScene(d.simScene) : T.simArm }] : []),
        ...(d.bySource ? [{ label: T.recordedWith, value: T.merge.bySource(d.bySource) }] : []),
        // the real episodes of a merged dataset have no such result to miss
        ...(d.successes ? [{ label: T.simResult, value: sceneText(T.simSuccesses(d.successes, d.bySource?.sim ?? d.episodes), d.simScene) }] : []),
        ...(d.mergedFrom.length ? [{ label: T.merge.from, value: T.merge.origins(d.mergedFrom) }] : []),
        { label: T.colRoot, value: d.root },
        ...(from ? [{ label: T.addedFrom, value: origin + when }] : []),
        { label: T.folder, value: d.path, mono: true },
      ];
    },
    // The boxes and the text field show one choice: the text is what is kept.
    episodeChoice(d) {
      const total = Number.isInteger(d.episodes) ? d.episodes : 0;
      const typed = this.episodesToDelete.trim();
      const parsed = typed ? parseEpisodes(typed) : [];
      const chosen = new Set(parsed || []);
      const marks = new Map((d.timingEpisodes || []).map((e) => [e.index, e.text]));
      const outside = total > 0 && [...chosen].some((n) => n >= total);
      const why = !parsed ? T.episodesBad : outside ? T.episodesRange(total)
        : total > 0 && chosen.size >= total ? T.episodesAll : "";
      return {
        boxes: total <= 500 ? Array.from({ length: total }, (_, n) => {
          const why = marks.get(n) || "";
          return { n: n + 1, on: chosen.has(n), why, name: why || T.episodeName(n + 1) };
        }) : [],
        count: chosen.size,
        text: total > 0 && !why ? T.episodesChosen(chosen.size, total - chosen.size) : "",
        why,
      };
    },
    clearEpisodes() {
      this.episodesToDelete = "";
      document.querySelector("#episodes-delete")?.focus();
    },
    toggleEpisode(d, n) {
      const chosen = new Set((parseEpisodes(this.episodesToDelete) || []).filter((e) => e < d.episodes));
      if (!chosen.delete(n - 1)) chosen.add(n - 1);
      this.episodesToDelete = episodesText([...chosen].sort((a, b) => a - b));
      this.setDatasetError(d.id, "episodes", "");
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
        if (this.selectedDataset()?.id === row.id) {
          this.closeDataset();
          this.selected = null; // the user knows that it is gone
          this.datasetBack = row.id;
        }
        this.datasets = this.datasets.filter((d) => d.dataset_id !== row.id);
      }
      await this.loadDatasets();
    },
    datasetRows() {
      const datasets = this.datasets;
      return memoized(datasets, "datasetRows", () => datasets.map((d) => {
        const status = datasetStatus(d);
        const timing = timingEpisodes(d);
        const bySource = d.merged?.by_source || null;
        const attention = ["linked", "incomplete", "invalid", "timing", "motion"].includes(status.key);
        return {
          id: d.dataset_id,
          name: d.name,
          path: d.path || "",
          episodes: d.episodes ?? T.none,
          frames: d.frames?.toLocaleString("en-US") ?? T.none,
          duration: lengthText(d.frames, d.fps),
          status,
          // each dataset is in one group at most, so that the numbers add up
          group: status.key === "open" ? "" : attention ? "attention" : d.hub_revision ? "ready" : "local",
          search: `${d.name}\n${d.task || ""}`.toLowerCase(),
          twin: datasets.some((o) => o !== d && o.name === d.name),
          linked: Boolean(d.linked),
          imported: d.imported || null,
          sim: d.source === "sim",
          sourceTag: d.source !== "mixed" ? "" : bySource && Object.keys(bySource).sort().join() === "real,sim" ? T.merge.tag : T.merge.tagOther,
          bySource: d.source === "mixed" ? bySource : null,
          mergedFrom: d.merged?.sources || [],
          own: !d.linked && d.root_kind === "write" && !d.name.includes("/"),
          recordingStatus: d.recording_status || "",
          calibration: d.calibration_ok,
          cameraCount: d.cameras ? d.cameras.length : T.none,
          fps: d.fps ?? T.none,
          cameras: (d.cameras || []).join(", ") || T.none,
          task: d.task || T.none,
          writable: d.root_kind === "write",
          hub: d.hub || "",
          repo: (d.hub || "").split("/datasets/")[1] || "",
          revision: d.hub_revision || "",
          revisionStatus: T.revisionStates[d.revision_status] || T.revisionStates.unverified,
          localChanges: d.revision_status === "local_changes",
          hubCheck: d.hub_state
            ? `${T.remoteStates[d.hub_state.state]}${d.hub_state.state !== "hub_verified" && d.hub_state.detail ? ` (${d.hub_state.detail})` : ""} · ${d.hub_state.checked_at.replace("T", " ")}`
            : "",
          hubCheckBad: Boolean(d.hub_state && ["hub_differs", "unreachable", "no_login"].includes(d.hub_state.state)),
          // sending only reads: older and read-only datasets too (the job checks them first)
          canSend: !d.linked && !["in_progress", "incomplete", "invalid"].includes(d.recording_status),
          // the agent checks the rest (frame rate, calibration, cameras) when recording starts
          canContinue: !d.imported && !d.merged && d.source !== "mixed" && canEdit(d),
          canEdit: canEdit(d),
          canDelete: !d.linked && d.root_kind === "write" && d.recording_status !== "in_progress" && !d.name.includes("/"),
          problems: (d.problems || []).join(" · "),
          warnings: d.warnings || [],
          timing: timingText(d, timing),
          timingEpisodes: timing,
          successes: d.successes || null,
          simScene: d.sim_scene, // null: several, or none; undefined: an older agent
          date: d.created_at ? shortDate(d.created_at) : T.none,
          day: dayText(d.created_at),
          root: T.rootKinds[d.root_kind] || d.root_kind || T.none,
        };
      }));
    },
};
