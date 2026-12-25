"use strict";
// Settings page: sections, device settings with restart, trash and training limit.

const SETTINGS_URL = "/api/settings";
const SETTINGS_TABS = ["general", "device", "recording", "storage", "hub", "training", "targets", "safety"];
const RECORDING_KEYS = [
  "preview.fps", "preview.width", "preview.quality", "preview.during_recording",
  "loop.record_hz", "record.streaming_encode",
];
const STORAGE_KEYS = ["datasets.write_root", "datasets.read_roots"];
const ALL_DRAFT_KEYS = [...RECORDING_KEYS, ...STORAGE_KEYS, "max_job_usd"];
const NUMERIC_SETTINGS_KEYS = ["preview.fps", "preview.width", "preview.quality", "loop.record_hz"];

function settingsValuesEqual(key, a, b) {
  if (key === "datasets.read_roots") return sameList(a || [], b || []);
  if (key === "record.streaming_encode") return Boolean(a) === Boolean(b);
  if (NUMERIC_SETTINGS_KEYS.includes(key)) return Number(a) === Number(b);
  if (key === "max_job_usd") return String(a ?? "").trim() === String(b ?? "").trim();
  return String(a ?? "") === String(b ?? "");
}

function mergeSettingsDraft(prevData, nextData, currentDraft, resetKeys = []) {
  if (!currentDraft || !prevData) return cloneDraft(nextData);
  const prevDraft = cloneDraft(prevData);
  const nextDraft = cloneDraft(nextData);
  const resetSet = new Set(resetKeys);
  const merged = {
    ...currentDraft,
    "datasets.read_roots": Array.isArray(currentDraft["datasets.read_roots"])
      ? [...currentDraft["datasets.read_roots"]]
      : [],
  };
  for (const key of ALL_DRAFT_KEYS) {
    if (resetSet.has(key) || settingsValuesEqual(key, currentDraft[key], prevDraft[key])) {
      merged[key] = key === "datasets.read_roots" ? [...nextDraft[key]] : nextDraft[key];
    }
  }
  return merged;
}

function isFileChangedConflict(status, message) {
  return status === 409 && /changed|reload/i.test(String(message || ""));
}

function cloneDraft(data) {
  const v = data?.device?.values || {};
  return {
    "preview.fps": v["preview.fps"] ?? 15,
    "preview.width": v["preview.width"] ?? 640,
    "preview.quality": v["preview.quality"] ?? 70,
    "preview.during_recording": v["preview.during_recording"] ?? "low",
    "loop.record_hz": v["loop.record_hz"] ?? 30,
    "record.streaming_encode": Boolean(v["record.streaming_encode"]),
    "datasets.write_root": v["datasets.write_root"] ?? "",
    "datasets.read_roots": Array.isArray(v["datasets.read_roots"]) ? [...v["datasets.read_roots"]] : [],
    max_job_usd: data?.training?.max_job_usd ?? "",
  };
}

function sameList(a, b) {
  return Array.isArray(a) && Array.isArray(b) && a.length === b.length && a.every((v, i) => v === b[i]);
}

const settingsMixin = {
    settingsTab: "general",
    settingsData: null,
    settingsDraft: null,
    settingsKeepOldRoot: true,
    settingsNewReadRoot: "",
    settingsPicker: null, // null | "write_root" | "read_root"
    settingsLoading: false,
    settingsSaving: false,
    settingsError: "",
    settingsConflict: false,
    settingsNotice: "",
    settingsAsk: 0,
    settingsLimitAsk: null, // {amount, current, revision}
    trashEmptyAsk: null, // [entry, ...] confirmed snapshot
    trashEmptyRoot: "", // the folder they are in
    trashBusy: false,
    trashError: "",

    async loadSettings(opts = {}) {
      const { resetKeys = [], clearError = false } = opts && typeof opts === "object" ? opts : {};
      const mine = ++this.settingsAsk;
      this.settingsLoading = true;
      if (clearError) {
        this.settingsError = "";
        this.settingsConflict = false;
      }
      try {
        const r = await panelFetch(SETTINGS_URL);
        if (mine !== this.settingsAsk) return;
        if (!r.ok) {
          this.settingsError = await refusalReason(r);
          return;
        }
        const data = await r.json();
        if (mine !== this.settingsAsk) return;
        const prev = this.settingsData;
        const prevTrash = (prev?.storage?.trash || []).map((t) => t.entry);
        const nextTrash = (data.storage?.trash || []).map((t) => t.entry);
        if (this.trashEmptyAsk && !sameList(prevTrash, nextTrash)) this.trashEmptyAsk = null;
        if (this.settingsLimitAsk && prev?.training?.revision !== data.training?.revision) {
          this.settingsLimitAsk = null;
        }
        this.settingsData = data;
        this.settingsDraft = mergeSettingsDraft(prev, data, this.settingsDraft, resetKeys);
        if (resetKeys.includes("datasets.write_root")) this.settingsKeepOldRoot = true;
        if (clearError) {
          this.settingsError = "";
          this.settingsConflict = false;
        }
      } catch (e) {
        if (mine === this.settingsAsk) this.settingsError = T.netError;
      } finally {
        if (mine === this.settingsAsk) this.settingsLoading = false;
      }
    },
    reloadSettings() {
      return this.loadSettings({ clearError: true });
    },
    settingsKeyChanged(key) {
      if (!this.settingsData || !this.settingsDraft) return false;
      const saved = key === "max_job_usd"
        ? this.settingsData.training?.max_job_usd
        : this.settingsData.device?.values?.[key];
      return !settingsValuesEqual(key, saved, this.settingsDraft[key]);
    },
    settingsSectionDirty(section) {
      if (section === "recording") return RECORDING_KEYS.some((k) => this.settingsKeyChanged(k));
      if (section === "storage") return STORAGE_KEYS.some((k) => this.settingsKeyChanged(k));
      if (section === "training") return this.settingsKeyChanged("max_job_usd");
      return false;
    },
    recordRateOptions() {
      const teleop = Number(this.settingsData?.device?.teleop_hz) || 60;
      const out = [];
      const minRate = teleop >= 5 ? 5 : 1;
      for (let r = minRate; r <= teleop; r++) {
        if (teleop % r === 0) out.push(r);
      }
      const cur = Number(this.settingsDraft?.["loop.record_hz"]);
      if (Number.isInteger(cur) && cur > 0 && teleop % cur === 0 && !out.includes(cur)) {
        out.unshift(cur);
      }
      return out;
    },
    settingsSaveWhy(section) {
      if (!this.operator) return T.viewOnlyWhy;
      if (!this.settingsData) return "";
      if (section === "training") {
        if (this.settingsData.training?.error) return this.settingsData.training.error;
        return "";
      }
      const dev = this.settingsData.device;
      if (!dev?.editable) return dev?.reason || T.settingsNotEditable;
      if (!this.connected || !this.statusReady || this.status.worker_stale) return T.setup.needConnection;
      if (this.status.transitioning) return T.setup.waitTransition;
      if (this.status.state !== "DISCONNECTED") return T.settingsDisconnectFirst;
      if (this.recordingActive()) return T.setup.finishRecording;
      if (this.activeJobs() > 0) return T.settingsJobsRunning;
      return "";
    },
    settingsCanSave(section) {
      return !this.settingsSaving && !this.settingsSaveWhy(section) && this.settingsSectionDirty(section);
    },
    buildDeviceChanges(section) {
      const keys = section === "recording" ? RECORDING_KEYS : STORAGE_KEYS;
      const changes = {};
      for (const key of keys) {
        if (!this.settingsKeyChanged(key)) continue;
        if (["preview.width", "preview.quality", "loop.record_hz"].includes(key)) {
          changes[key] = Math.round(Number(this.settingsDraft[key]));
        } else if (key === "preview.fps") {
          changes[key] = Number(this.settingsDraft[key]);
        } else if (key === "record.streaming_encode") {
          changes[key] = Boolean(this.settingsDraft[key]);
        } else if (key === "datasets.read_roots") {
          changes[key] = [...this.settingsDraft[key]];
        } else {
          changes[key] = String(this.settingsDraft[key]).trim();
        }
      }
      if (section === "storage" && "datasets.write_root" in changes) {
        const oldRoot = this.settingsData.device.values["datasets.write_root"];
        const newRoot = changes["datasets.write_root"];
        const base = [...(this.settingsDraft["datasets.read_roots"] || [])];
        if (this.settingsKeepOldRoot && oldRoot && oldRoot !== newRoot && !base.includes(oldRoot)) {
          base.push(oldRoot);
        }
        changes["datasets.read_roots"] = base;
      }
      return changes;
    },
    async saveDeviceSettings(section, event) {
      if (event?.detail > 1 || !this.settingsCanSave(section)) return;
      const changes = this.buildDeviceChanges(section);
      if (!Object.keys(changes).length) return;
      this.settingsSaving = true;
      this.settingsError = "";
      this.settingsConflict = false;
      this.settingsNotice = "";
      try {
        const r = await panelFetch(`${SETTINGS_URL}/device`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ changes, revision: this.settingsData.device.revision }),
        });
        if (!r.ok) {
          const why = await refusalReason(r);
          this.settingsError = why;
          if (isFileChangedConflict(r.status, why)) this.settingsConflict = true;
          return;
        }
        const res = await r.json();
        this.settingsPicker = null;
        this.settingsNotice = res.backup ? T.settingsSavedBackup(res.backup) : T.settingsSaved;
        await this.loadSettings({ resetKeys: section === "recording" ? RECORDING_KEYS : STORAGE_KEYS });
        this.loadConfig();
        if (section === "storage") this.loadDatasets();
      } catch (e) {
        this.settingsError = T.netError;
      } finally {
        this.settingsSaving = false;
      }
    },
    openSettingsPicker(target) {
      if (!this.operator) return;
      this.settingsPicker = this.settingsPicker === target ? null : target;
      if (this.settingsPicker) {
        const start = target === "write_root" ? this.settingsDraft?.["datasets.write_root"] || "" : "";
        this.loadImportFolders(start);
      }
    },
    settingsPickerSelected(path) {
      if (this.settingsPicker === "write_root") return this.settingsDraft?.["datasets.write_root"] === path;
      return this.settingsNewReadRoot === path;
    },
    pickSettingsFolder(entry) {
      if (this.settingsPicker === "write_root") this.settingsDraft["datasets.write_root"] = entry.path;
      else this.settingsNewReadRoot = entry.path;
      this.loadImportFolders(entry.path);
    },
    useCurrentPickerFolder() {
      const path = this.importFolder?.path;
      if (!path || !this.settingsDraft) return;
      if (this.settingsPicker === "write_root") {
        this.settingsDraft["datasets.write_root"] = path;
      } else if (this.settingsPicker === "read_root") {
        this.addReadRoot(path);
      }
      this.settingsPicker = null;
    },
    addReadRoot(path = this.settingsNewReadRoot) {
      const clean = String(path || "").trim();
      if (!clean || !this.settingsDraft) return;
      if (!this.settingsDraft["datasets.read_roots"].includes(clean)) {
        this.settingsDraft["datasets.read_roots"] = [...this.settingsDraft["datasets.read_roots"], clean];
      }
      this.settingsNewReadRoot = "";
    },
    removeReadRoot(path) {
      if (!this.settingsDraft) return;
      this.settingsDraft["datasets.read_roots"] = this.settingsDraft["datasets.read_roots"].filter((p) => p !== path);
    },
    onTrainingLimitInput() {
      this.settingsLimitAsk = null;
    },
    async _postTrainingLimit(amount, revision, confirmIncrease) {
      this.settingsSaving = true;
      this.settingsError = "";
      this.settingsConflict = false;
      this.settingsNotice = "";
      try {
        const r = await panelFetch(`${SETTINGS_URL}/training`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            max_job_usd: amount,
            revision,
            confirm_increase: Boolean(confirmIncrease),
          }),
        });
        if (!r.ok) {
          const why = await refusalReason(r);
          this.settingsError = why;
          if (isFileChangedConflict(r.status, why)) this.settingsConflict = true;
          return;
        }
        this.settingsNotice = T.settingsSaved;
        await this.loadSettings({ resetKeys: ["max_job_usd"] });
      } catch (e) {
        this.settingsError = T.netError;
      } finally {
        this.settingsSaving = false;
      }
    },
    async saveTrainingLimit(event) {
      if (event?.detail > 1 || !this.settingsCanSave("training")) return;
      const amount = String(this.settingsDraft.max_job_usd ?? "").trim();
      const current = String(this.settingsData.training?.max_job_usd ?? "").trim();
      const numAmount = Number(amount);
      const numCurrent = Number(current);
      if (Number.isFinite(numAmount) && Number.isFinite(numCurrent) && numAmount > numCurrent) {
        this.settingsLimitAsk = { amount, current, revision: this.settingsData.training.revision };
        return;
      }
      this.settingsLimitAsk = null;
      await this._postTrainingLimit(amount, this.settingsData.training.revision, false);
    },
    async confirmTrainingLimit(event) {
      if (event?.detail > 1 || !this.settingsLimitAsk || this.settingsSaving || !this.operator) return;
      const { amount, revision } = this.settingsLimitAsk;
      this.settingsLimitAsk = null;
      await this._postTrainingLimit(amount, revision, true);
    },
    async restoreTrashEntry(entry) {
      if (!this.operator || this.trashBusy) return;
      this.trashBusy = true;
      this.trashError = "";
      try {
        const r = await panelFetch("/api/trash/restore", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ entry, root: this.settingsData?.storage?.root }),
        });
        if (!r.ok) {
          this.trashError = await refusalReason(r);
          return;
        }
        this.settingsNotice = T.settingsRestored;
        await this.loadSettings();
        this.loadDatasets();
      } catch (e) {
        this.trashError = T.netError;
      } finally {
        this.trashBusy = false;
      }
    },
    trashEmptyNames() {
      const set = new Set(this.trashEmptyAsk || []);
      return (this.settingsData?.storage?.trash || []).filter((t) => set.has(t.entry)).map((t) => t.name);
    },
    askEmptyTrash() {
      if (!this.operator || this.trashBusy) return;
      const entries = (this.settingsData?.storage?.trash || []).map((t) => t.entry);
      if (!entries.length) return;
      this.trashError = "";
      this.trashEmptyAsk = [...entries];
      this.trashEmptyRoot = this.settingsData.storage.root;
    },
    async confirmEmptyTrash() {
      const entries = this.trashEmptyAsk;
      const root = this.trashEmptyRoot;
      if (!this.operator || this.trashBusy || !entries?.length) return;
      this.trashEmptyAsk = null;
      this.trashBusy = true;
      this.trashError = "";
      try {
        const r = await panelFetch("/api/trash/empty", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ entries, root }),
        });
        if (!r.ok) {
          this.trashError = await refusalReason(r);
          return;
        }
        const res = await r.json();
        this.settingsNotice = T.settingsEmptied(res.deleted ?? entries.length);
        await this.loadSettings();
      } catch (e) {
        this.trashError = T.netError;
      } finally {
        this.trashBusy = false;
      }
    },
    safetyRows() {
      const s = this.settingsData?.safety;
      if (!s) return [];
      const t = s.temperature_c || {};
      const v = s.voltage_v || {};
      return [
        { label: T.cfgEstop, value: s.estop_mode || T.none },
        { label: T.settingsTempLimits, value: T.tempScale(t.warn ?? T.none, t.stop ?? T.none) },
        { label: `${T.follower} ${T.diagnostics.voltage}`, value: T.voltScale(v.follower?.warn ?? T.none, v.follower?.stop ?? T.none) },
        { label: `${T.leader} ${T.diagnostics.voltage}`, value: T.voltScale(v.leader?.warn ?? T.none, v.leader?.stop ?? T.none) },
      ];
    },
};
