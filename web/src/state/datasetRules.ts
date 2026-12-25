import { text } from "../text/en";
import type { Dataset } from "./recording";

export const DATASET_NAME_RE = /^[a-z0-9][a-z0-9_-]{0,63}$/;

export interface StatusBadge {
  key: "recording" | "unfinished" | "problem" | "hub" | "ready";
  tone: "ok" | "warn" | "stop" | "off";
  label: string;
}

export interface DetailCheck {
  key: string;
  ok: boolean;
  tone: "ok" | "warn" | "stop" | "off";
  label: string;
  hint?: string;
}

export function formatDuration(frames: number | null | undefined, fps: number | null | undefined): string {
  if (typeof frames !== "number" || !Number.isFinite(frames) || typeof fps !== "number" || !(fps > 0)) {
    return text.datasets.none;
  }
  return formatSeconds(frames / fps);
}

export function formatSeconds(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds < 0) return text.datasets.none;
  const total = Math.round(seconds);
  const h = Math.floor(total / 3600);
  const min = Math.floor(total / 60) % 60;
  const s = total % 60;
  const parts = h ? [[h, "h"], [min, "min"]] as const : [[min, "min"], [s, "s"]] as const;
  return parts.filter(([n]) => n > 0).map(([n, u]) => `${n} ${u}`).join(" ") || "0 s";
}

export function formatBytes(bytes: number | null | undefined): string {
  if (typeof bytes !== "number" || !Number.isFinite(bytes) || bytes < 0) return text.datasets.none;
  if (bytes === 0) return "0 KB";
  if (bytes < 1e6) return `${Math.max(1, Math.round(bytes / 1e3))} KB`;
  if (bytes < 1e9) return `${(bytes / 1e6).toFixed(bytes < 1e8 ? 1 : 0)} MB`;
  return `${(bytes / 1e9).toFixed(bytes < 1e10 ? 1 : 0)} GB`;
}

export function formatDay(iso: string | null | undefined): string {
  if (!iso) return text.datasets.none;
  const day = new Date(iso);
  if (Number.isNaN(day.getTime())) return text.datasets.none;
  const now = new Date();
  if (day.toDateString() === now.toDateString()) return text.datasets.today;
  const year = day.getFullYear() === now.getFullYear() ? undefined : "numeric";
  return day.toLocaleDateString("en-GB", { day: "numeric", month: "short", year });
}

export function formatDate(iso: string | null | undefined): string {
  if (!iso) return text.datasets.none;
  const day = new Date(iso);
  if (Number.isNaN(day.getTime())) return text.datasets.none;
  return day.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });
}

export function rowSource(row: Dataset): "real" | "sim" | "mixed" | "mock" | "unknown" {
  if (row.source === "real" || row.source === "sim" || row.source === "mixed" || row.source === "mock") {
    return row.source;
  }
  return "unknown";
}

export function datasetNeedsAttention(row: Dataset): boolean {
  if (row.recording_status === "in_progress") return false;
  return Boolean(
    row.linked
    || row.recording_status === "incomplete"
    || row.recording_status === "invalid"
    || (row.problems && row.problems.length > 0)
    || (row.timing_problems && row.timing_problems > 0)
    || (row.warnings && row.warnings.length > 0),
  );
}

export function datasetStatus(row: Dataset): StatusBadge {
  const s = text.datasets.status;
  if (row.recording_status === "in_progress") return { key: "recording", tone: "warn", label: s.recording! };
  if (row.linked || row.recording_status === "invalid") return { key: "problem", tone: "stop", label: s.problem! };
  if (row.recording_status === "incomplete") return { key: "unfinished", tone: "warn", label: s.unfinished! };
  if ((row.problems?.length ?? 0) > 0 || (row.timing_problems ?? 0) > 0 || (row.warnings?.length ?? 0) > 0) {
    return { key: "problem", tone: "warn", label: s.problem! };
  }
  if (row.revision_status === "uploaded") return { key: "hub", tone: "ok", label: s.hub! };
  return { key: "ready", tone: "ok", label: s.ready! };
}

export function isOwnDataset(row: Dataset): boolean {
  return !row.linked && row.root_kind === "write" && !row.name.includes("/");
}

export function blockedWhy(row: Dataset): string {
  const w = text.datasets.why;
  if (row.recording_status === "in_progress") return w.openSession;
  if (row.linked) return (row.problems ?? []).join(" · ") || w.notOwn;
  if (row.recording_status === "incomplete") return w.incomplete(row.name);
  if (row.recording_status === "invalid") return w.invalid(row.name);
  return "";
}

export function canSendDataset(row: Dataset): boolean {
  return !row.linked && !["in_progress", "incomplete", "invalid"].includes(row.recording_status ?? "");
}

export function canEditDataset(row: Dataset): boolean {
  return isOwnDataset(row) && ["complete", "repaired"].includes(row.recording_status ?? "");
}

export function canContinueDataset(row: Dataset): boolean {
  return !row.imported && !row.merged && row.source !== "mixed" && canEditDataset(row);
}

export function canDeleteDataset(row: Dataset): boolean {
  return isOwnDataset(row) && row.recording_status !== "in_progress";
}

export function editWhy(row: Dataset, operator: boolean): string {
  if (canEditDataset(row)) return operator ? "" : text.datasets.why.viewOnly;
  return blockedWhy(row) || (isOwnDataset(row) ? text.datasets.why.unchecked : text.datasets.why.notOwn);
}

export function removeWhy(row: Dataset, operator: boolean): string {
  if (canDeleteDataset(row)) return operator ? "" : text.datasets.why.viewOnly;
  if (row.recording_status === "in_progress") return text.datasets.why.openSession;
  if (row.linked) return (row.problems ?? []).join(" · ") || text.datasets.why.notOwn;
  return text.datasets.why.notOwn;
}

export function replayWhy(row: Dataset, operator: boolean, simOrMock: boolean, state: string): string {
  const blocked = blockedWhy(row);
  if (blocked) return blocked;
  if (!(row.episodes && row.episodes > 0)) return text.datasets.why.noEpisodes;
  if (!simOrMock) return text.datasets.why.replaySimOnly;
  if (["RECORDING", "RESETTING", "SAVING"].includes(state)) return text.datasets.why.replayRecording;
  if (["PARKING", "POLICY", "REPLAY"].includes(state)) return text.datasets.why.replayMoving;
  return operator ? "" : text.datasets.why.viewOnly;
}

export function compatibilityHint(base: Dataset, other: Dataset): "fps" | "cameras" | "both" | null {
  if (base.dataset_id === other.dataset_id) return null;
  const diffFps = Boolean(base.fps && other.fps && base.fps !== other.fps);
  const camsA = [...(base.cameras ?? [])].sort().join(",");
  const camsB = [...(other.cameras ?? [])].sort().join(",");
  const diffCams = camsA !== camsB;
  if (diffFps && diffCams) return "both";
  if (diffFps) return "fps";
  if (diffCams) return "cameras";
  return null;
}

export const MAX_EPISODE_SPAN = 1000;
export const MAX_EPISODE_SELECT = 1000;
export const MAX_EPISODE_BOXES = 500;

export type EpisodeParseResult =
  | { episodes: number[]; error: "" }
  | { episodes: null; error: "bad" | "range" };

export function parseEpisodesChecked(input: string, total?: number): EpisodeParseResult {
  const out = new Set<number>();
  for (const part of String(input).split(",")) {
    const match = /^\s*(\d+)\s*(?:-\s*(\d+)\s*)?$/.exec(part);
    if (!match) return { episodes: null, error: "bad" };
    const from = Number(match[1]);
    const to = match[2] === undefined ? from : Number(match[2]);
    if (!Number.isSafeInteger(from) || !Number.isSafeInteger(to) || from < 1 || to < from) {
      return { episodes: null, error: "bad" };
    }
    if (total !== undefined) {
      if (!Number.isSafeInteger(total) || total < 1 || to > total) {
        return { episodes: null, error: "range" };
      }
    }
    if (to - from > MAX_EPISODE_SPAN || out.size + (to - from + 1) > MAX_EPISODE_SELECT) {
      return { episodes: null, error: "bad" };
    }
    for (let n = from; n <= to; n++) out.add(n - 1);
  }
  return { episodes: [...out].sort((a, b) => a - b), error: "" };
}

export function parseEpisodes(input: string, total?: number): number[] | null {
  return parseEpisodesChecked(input, total).episodes;
}

export function episodesText(episodes: number[]): string {
  const runs: [number, number][] = [];
  for (const n of episodes) {
    const last = runs.at(-1);
    if (last && last[1] === n - 1) last[1] = n;
    else runs.push([n, n]);
  }
  return runs.map(([a, b]) => (a === b ? `${a + 1}` : `${a + 1}${b - a > 1 ? "-" : ", "}${b + 1}`)).join(", ");
}

export function datasetChecks(row: Dataset): DetailCheck[] {
  const c = text.datasets.checks;
  const w = text.datasets.why;
  const list: DetailCheck[] = [];
  if (row.linked) {
    list.push({ key: "linked", ok: false, tone: "stop", label: (row.problems ?? []).join(" · ") || w.notOwn });
  }
  const st = row.recording_status;
  if (st === "complete") list.push({ key: "state", ok: true, tone: "ok", label: row.imported ? c.added : c.complete });
  else if (st === "repaired") list.push({ key: "state", ok: true, tone: "ok", label: c.repaired, hint: c.repairedNote });
  else if (st === "in_progress") list.push({ key: "state", ok: false, tone: "off", label: c.open, hint: w.openSession });
  else if (st === "incomplete") list.push({ key: "state", ok: false, tone: "stop", label: c.incomplete, hint: w.incomplete(row.name) });
  else if (st === "invalid") {
    const details = [!row.linked && (row.problems ?? []).join(" · "), w.invalid(row.name)].filter(Boolean).join(" · ");
    list.push({ key: "state", ok: false, tone: "stop", label: c.invalid, hint: details });
  } else {
    list.push({ key: "state", ok: true, tone: "off", label: c.noRecord });
  }
  if ((row.timing_problems ?? 0) > 0) {
    list.push({ key: "timing", ok: false, tone: "warn", label: c.timingProblems(row.timing_problems!), hint: c.timingNote });
  }
  for (const [idx, warning] of (row.warnings ?? []).entries()) {
    list.push({ key: `warn-${idx}`, ok: false, tone: "warn", label: warning, hint: c.motionNote });
  }
  if (!st || row.imported) return list;
  if (!row.timing_problems && st !== "in_progress") {
    list.push({ key: "timing-ok", ok: true, tone: "ok", label: c.timingOk });
  }
  if (row.calibration_ok === true) list.push({ key: "calib", ok: true, tone: "ok", label: c.calibSame });
  else if (row.calibration_ok === false) list.push({ key: "calib", ok: false, tone: "warn", label: c.calibOther, hint: c.calibOtherNote });
  else list.push({ key: "calib", ok: true, tone: "off", label: c.calibNone, hint: c.calibNoneNote });
  return list;
}
