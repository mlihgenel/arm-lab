"use strict";
// Add dataset: choose a folder on the agent computer or a Hugging Face repo, preview, then copy.

const IMPORT_URL = "/api/import";
const IMPORT_STEPS = ["choose", "check", "copy"];

function formatBytes(bytes) {
  if (!Number.isFinite(bytes) || bytes < 0) return T.none;
  if (bytes < 1e6) return `${Math.max(1, Math.round(bytes / 1e3))} KB`;
  if (bytes < 1e9) return `${(bytes / 1e6).toFixed(bytes < 1e8 ? 1 : 0)} MB`;
  return `${(bytes / 1e9).toFixed(bytes < 1e10 ? 1 : 0)} GB`;
}

const importMixin = {
    datasetAdd: false,
    importStep: "choose", // choose | check | copy
    importSource: "folder", // folder | hub
    importFolder: null, // {path, parent, shortcuts, folders, truncated}
    importFolderLoading: false,
    importFolderError: "",
    importPath: "",
    importRepo: "",
    importRevision: "",
    importChecking: false,
    importError: "",
    importPlan: null,
    importReviewed: null, // exact request body that produced importPlan
    importFolderAsk: 0, // generation for folder browser requests
    importAsk: 0, // generation for preview requests
    importName: "",
    importSubmitting: false,
    importJobId: null,
    importJobName: "",
    importJobRefreshed: null,

    openDatasetAdd() {
      if (!this.operator) return;
      location.hash = "#/datasets/add";
    },
    enterDatasetAdd() {
      this.datasetAdd = true;
      if (this.importJobId) {
        this.importStep = "copy";
        this.loadJobs();
        return;
      }
      if (this.importStep === "copy") this.importStep = "choose";
      if (this.importStep === "choose" && this.importSource === "folder" && !this.importFolder && this.operator) {
        this.loadImportFolders();
      }
    },
    leaveDatasetAdd() {
      if (!this.datasetAdd) return;
      this.datasetAdd = false;
      this.importFolderAsk++;
      this.importAsk++;
      this.importChecking = false;
      this.importFolderLoading = false;
      if (!this.importJobId) {
        this.importPlan = null;
        this.importReviewed = null;
        this.importStep = "choose";
      }
    },
    importStepIndex() { return Math.max(0, IMPORT_STEPS.indexOf(this.importStep)); },
    importComputerLabel() {
      const host = this.machineName();
      return host ? T.importFolderOn(host) : T.importFolderHere;
    },
    importOtherComputerNote() {
      return T.importOtherComputer(this.machineName() || T.importThisComputer);
    },
    setImportSource(source) {
      if (source === this.importSource) return;
      this.importSource = source;
      this.importSourceChanged();
      if (source === "folder" && !this.importFolder && this.operator) this.loadImportFolders();
    },
    importSourceChanged() {
      this.importAsk++;
      this.importChecking = false;
      this.importPlan = null;
      this.importReviewed = null;
      this.importError = "";
      if (this.importStep === "check") this.importStep = "choose";
    },
    importBackToChoose() {
      this.importAsk++;
      this.importChecking = false;
      this.importPlan = null;
      this.importReviewed = null;
      this.importError = "";
      this.importStep = "choose";
    },
    async loadImportFolders(path = "") {
      if (!this.operator) return;
      const mine = ++this.importFolderAsk;
      this.importFolderLoading = true;
      this.importFolderError = "";
      try {
        const body = path ? { path } : {};
        const r = await panelFetch(`${IMPORT_URL}/folders`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        });
        if (mine !== this.importFolderAsk || (!this.datasetAdd && !this.settingsPicker)) return;
        if (!r.ok) {
          this.importFolderError = await refusalReason(r);
          return;
        }
        this.importFolder = await r.json();
      } catch (e) {
        if (mine === this.importFolderAsk && (this.datasetAdd || this.settingsPicker)) this.importFolderError = T.netError;
      } finally {
        if (mine === this.importFolderAsk) this.importFolderLoading = false;
      }
    },
    folderBrowserSelected(path) {
      return this.settingsPicker ? this.settingsPickerSelected(path) : this.importPath === path;
    },
    folderBrowserPick(entry) {
      if (this.settingsPicker) this.pickSettingsFolder(entry);
      else this.pickImportFolder(entry);
    },
    pickImportFolder(entry) {
      this.importSourceChanged();
      this.importPath = entry.path;
      if (!entry.dataset) this.loadImportFolders(entry.path);
    },
    importRequestBody() {
      if (this.importSource === "folder") {
        const path = this.importPath.trim();
        return path ? { source: "folder", path } : null;
      }
      const repo_id = this.importRepo.trim();
      if (!repo_id) return null;
      const revision = this.importRevision.trim();
      return revision ? { source: "hub", repo_id, revision } : { source: "hub", repo_id };
    },
    importCheckWhy() {
      if (!this.operator) return T.viewOnlyWhy;
      if (this.importChecking) return "";
      if (!this.importRequestBody()) {
        return this.importSource === "folder" ? T.importNeedFolder : T.importNeedRepo;
      }
      return "";
    },
    importCanCheck() { return !this.importChecking && !this.importCheckWhy(); },
    async previewImport(event) {
      if (event?.detail > 1 || !this.importCanCheck()) return;
      const body = this.importRequestBody();
      if (!body) return;
      const mine = ++this.importAsk;
      this.importChecking = true;
      this.importError = "";
      this.importPlan = null;
      this.importReviewed = null;
      try {
        const r = await panelFetch(`${IMPORT_URL}/preview`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        });
        if (mine !== this.importAsk || !this.datasetAdd || !this.operator) return;
        if (!r.ok) {
          this.importError = await refusalReason(r);
          return;
        }
        const data = await r.json();
        if (mine !== this.importAsk || !this.datasetAdd || !this.operator) return;
        this.importPlan = data.plan;
        this.importReviewed = body;
        this.importName = data.plan.name || "";
        this.importStep = "check";
      } catch (e) {
        if (mine === this.importAsk && this.datasetAdd) this.importError = T.netError;
      } finally {
        if (mine === this.importAsk) this.importChecking = false;
      }
    },
    importNameError() {
      const name = this.importName.trim();
      if (!DATASET_RE.test(name)) return T.datasetBad;
      if (this.datasets.some((d) => d.name === name && d.root_kind === "write")) return T.datasetExists;
      return "";
    },
    importStartWhy() {
      if (!this.operator) return T.viewOnlyWhy;
      if (!this.importPlan || !this.importReviewed) return T.importReviewFirst;
      if (this.importPlan.problems?.length) return this.importPlan.problems[0];
      return this.importNameError();
    },
    importCanStart() { return !this.importSubmitting && !this.importStartWhy(); },
    importFacts() {
      const p = this.importPlan;
      if (!p) return [];
      const cams = (p.cameras || []).map((c) => c.width && c.height ? `${c.name} ${c.width}\u00d7${c.height}` : c.name).join(", ") || T.none;
      const taskText = p.tasks?.length ? p.tasks.join(", ") + (p.tasks_more ? ` (+${p.tasks_more})` : "") : T.none;
      const files = p.skipped ? T.importFilesSkipped(p.files, p.skipped) : String(p.files);
      const sourceRow = this.importReviewed?.source === "hub"
        ? { label: T.hubTitle, value: `${this.importReviewed.repo_id}${p.revision ? ` (${String(p.revision).slice(0, 7)})` : ""}`, mono: true }
        : { label: T.folder, value: this.importReviewed?.path || T.none, mono: true };
      return [
        { label: T.colTask, value: taskText },
        { label: T.colEpisodes, value: String(p.episodes) },
        { label: T.colLength, value: lengthText(p.frames, p.fps) },
        { label: T.importFrames, value: `${Number(p.frames).toLocaleString("en-US")} at ${p.fps} fps` },
        { label: T.colCameras, value: cams },
        { label: T.importSize, value: `${formatBytes(p.bytes)} (${files})` },
        ...(p.license ? [{ label: T.importLicense, value: p.license }] : []),
        sourceRow,
      ];
    },
    importChecks() {
      const p = this.importPlan;
      if (!p) return [];
      const list = [{ mark: "\u2713", tone: "good", text: T.importV3Ok, note: "" }];
      if (p.problems?.length) {
        for (const msg of p.problems) list.push({ mark: "\u2717", tone: "bad", text: msg, note: "" });
      } else {
        list.push({ mark: "\u2713", tone: "good", text: T.importSpaceOk,
          note: T.importSpaceFree(formatBytes(p.free_bytes), this.machineName() || T.importThisComputer) });
      }
      for (const msg of p.warnings || []) list.push({ mark: "!", tone: "late", text: msg, note: "" });
      for (const msg of p.training_problems || []) list.push({ mark: "!", tone: "late", text: T.importCannotTrain(msg), note: "" });
      return list;
    },
    async startImport(event) {
      if (event?.detail > 1 || !this.importCanStart()) return;
      const reviewed = this.importReviewed;
      const plan = this.importPlan;
      const name = this.importName.trim();
      this.importSubmitting = true;
      this.importError = "";
      try {
        const r = await panelFetch(IMPORT_URL, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ ...reviewed, name, approval: plan.approval }),
        });
        if (!r.ok) {
          const { why, review } = await refusal(r);
          this.importError = why;
          if (review) {
            this.importPlan = null;
            this.importReviewed = null;
            this.importStep = "choose";
          }
          return;
        }
        const data = await r.json();
        this.importJobId = data.id;
        this.importJobName = name;
        this.importJobRefreshed = null;
        this.importPlan = null;
        this.importReviewed = null;
        this.importStep = "copy";
        await this.loadJobs();
      } catch (e) {
        this.importError = T.netError;
      } finally {
        this.importSubmitting = false;
      }
    },
    importJob() {
      if (!this.importJobId) return null;
      return this.jobs.find((j) => j.id === this.importJobId) || null;
    },
    importJobActive() {
      const job = this.importJob();
      return Boolean(this.importJobId && (!job || JOB_ACTIVE.includes(job.state)));
    },
    importJobFraction() {
      const job = this.importJob();
      if (!job || job.state !== "running" || !Number.isFinite(job.progress)) return null;
      return Math.min(99, Math.max(0, Math.floor(100 * job.progress))) / 100;
    },
    async observeImportJob() {
      const job = this.importJob();
      if (job?.state === "done" && this.importJobRefreshed !== job.id) {
        this.importJobRefreshed = job.id;
        await this.loadDatasets();
      }
    },
    importResultDataset() {
      if (!this.importJobName) return null;
      return this.datasetRows().find((d) => d.name === this.importJobName && d.writable) || null;
    },
    importNextStep() {
      const d = this.importResultDataset();
      if (!d) return { command: "list", label: T.datasetsBack, note: "" };
      if (d.revision) return { command: "train", label: T.datasetActions.train, note: T.importReadyTrain };
      return { command: "upload", label: T.datasetActions.upload, note: T.importNextUpload };
    },
    runImportNext() {
      const d = this.importResultDataset();
      const next = this.importNextStep();
      this.importResetJob();
      if (!d) { location.hash = "#/datasets"; return; }
      if (next.command === "train") location.hash = `#/training/new/dataset/${d.id}`;
      else {
        location.hash = `#/datasets/id:${d.id}`;
        this.$nextTick(() => this.openDatasetTab("upload"));
      }
    },
    openImportResult() {
      const d = this.importResultDataset();
      this.importResetJob();
      location.hash = d ? `#/datasets/id:${d.id}` : "#/datasets";
    },
    importResetJob() {
      this.importJobId = null;
      this.importJobName = "";
      this.importJobRefreshed = null;
      this.importStep = "choose";
      this.importError = "";
    },
    importTryAgain() {
      this.importResetJob();
    },
};
