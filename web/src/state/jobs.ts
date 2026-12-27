import { useEffect } from "react";
import { create } from "zustand";
import { api } from "../api/http";
import { every } from "./every";
import { usePanel } from "./panel";

export const JOB_ACTIVE = ["queued", "running"] as const;
const ACTIVITY_POLL_MS = 2000;
const BADGE_POLL_MS = 10_000;

export function isJobActive(job: { state: string }): boolean {
  return (JOB_ACTIVE as readonly string[]).includes(job.state);
}

export function activeJobCount(jobs: { state: string }[]): number {
  return jobs.filter(isJobActive).length;
}

export interface JobRow {
  id: string;
  kind: string;
  dataset: string | null;
  state: string;
  progress: number | null;
  phase: string | null;
  message: string | null;
  revision?: string | null;
  round?: string | null;
  dataset_id?: string | null;
  sources?: string[] | null;
  created_at?: string | null;
}

export interface Target {
  name: string;
  ssh: string;
}

export interface TransferPlan {
  destination: string;
  files: string[];
  replace: string[];
  remove: string[];
  changed_same_size?: string[];
  bytes: number;
  approval: string;
  account?: string | null;
  visibility?: string | null;
  remote_status?: { state: string; detail?: string | null } | null;
  warnings?: string[];
}

export interface ImportFolderEntry {
  name: string;
  path: string;
  dataset: boolean;
}

export interface ImportFolderListing {
  path: string;
  parent: string | null;
  shortcuts: { name: string; path: string }[];
  folders: ImportFolderEntry[];
  truncated: boolean;
}

export interface ImportPlan {
  name: string;
  name_free?: boolean;
  episodes: number;
  frames: number;
  fps: number;
  bytes: number;
  files: number;
  skipped?: number;
  cameras?: { name: string; width?: number | null; height?: number | null }[];
  tasks?: string[];
  tasks_more?: number;
  license?: string | null;
  revision?: string | null;
  warnings?: string[];
  training_problems?: string[];
  problems?: string[];
  free_bytes: number;
  approval: string;
}

export interface HubAccount {
  state?: string;
  user?: string | null;
  orgs?: string[];
  reason?: string | null;
}

export type ImportSourceRequest =
  | { source: "folder"; path: string }
  | { source: "hub"; repo_id: string; revision?: string };

interface JobsState {
  jobs: JobRow[];
  jobsLoaded: boolean;
  jobsError: boolean;
  targets: Target[];
}

const empty: JobsState = { jobs: [], jobsLoaded: false, jobsError: false, targets: [] };
export const useJobs = create<JobsState>(() => empty);

let jobsAsk = 0;
let targetsAsk = 0;

export function resetJobs() {
  jobsAsk++;
  targetsAsk++;
  useJobs.setState(empty, true);
}

export async function loadJobs(): Promise<JobRow[]> {
  const mine = ++jobsAsk;
  try {
    const data = await api<{ jobs?: JobRow[] }>("/api/jobs", { timeout: 10_000 });
    if (mine !== jobsAsk) return useJobs.getState().jobs;
    const jobs = Array.isArray(data.jobs) ? data.jobs : [];
    useJobs.setState({ jobs, jobsLoaded: true, jobsError: false });
    return jobs;
  } catch {
    if (mine === jobsAsk) useJobs.setState({ jobsError: true });
    return useJobs.getState().jobs;
  }
}

export async function loadTargets(): Promise<Target[]> {
  const mine = ++targetsAsk;
  try {
    const data = await api<{ targets?: Target[] }>("/api/targets", { timeout: 10_000 });
    if (mine !== targetsAsk) return useJobs.getState().targets;
    const targets = Array.isArray(data.targets) ? data.targets : [];
    useJobs.setState({ targets });
    return targets;
  } catch {
    return useJobs.getState().targets;
  }
}

export async function loadHubAccount(): Promise<HubAccount> {
  return api<HubAccount>("/api/hub", { timeout: 15_000 });
}

export async function previewTransfer(
  kind: "hub_push" | "ssh_send",
  dataset: string,
  dataset_id: string,
  params: Record<string, unknown>,
): Promise<TransferPlan> {
  const data = await api<{ plan: TransferPlan }>("/api/jobs/preview", {
    method: "POST",
    body: { kind, dataset, dataset_id, params },
    timeout: 60_000,
  });
  return data.plan;
}

export async function submitJob(
  kind: string,
  dataset: string,
  dataset_id: string | undefined,
  params: Record<string, unknown>,
): Promise<string> {
  const body = dataset_id
    ? { kind, dataset, dataset_id, params }
    : { kind, dataset, params };
  const data = await api<{ id: string }>("/api/jobs", {
    method: "POST",
    body,
    timeout: 30_000,
  });
  void loadJobs();
  return data.id;
}

export async function cancelJob(id: string): Promise<void> {
  await api(`/api/jobs/${encodeURIComponent(id)}/cancel`, { method: "POST", timeout: 10_000 });
  await loadJobs();
}

export async function loadJobLog(id: string): Promise<string> {
  const data = await api<{ log?: string }>(`/api/jobs/${encodeURIComponent(id)}/log`, {
    timeout: 10_000,
  });
  return typeof data.log === "string" ? data.log : "";
}

let watchFast = 0;
let watchTotal = 0;
let stopPoll: (() => void) | null = null;
let pollMs = 0;

function syncJobPoll() {
  const link = usePanel.getState().link;
  const active = activeJobCount(useJobs.getState().jobs) > 0;
  const wantMs = link === "open" && (watchFast > 0 || (watchTotal > 0 && active))
    ? (watchFast > 0 ? ACTIVITY_POLL_MS : BADGE_POLL_MS)
    : 0;
  if (wantMs === pollMs) return;
  stopPoll?.();
  stopPoll = wantMs > 0 ? every(wantMs, loadJobs) : null;
  pollMs = wantMs;
}

/** Poll jobs frequently while Activity is open, and slowly elsewhere while any job is active. */
export function useWatchJobs(onActivityPage: boolean) {
  const link = usePanel((panel) => panel.link);
  const active = useJobs((state) => activeJobCount(state.jobs) > 0);

  useEffect(() => {
    const wasFast = watchFast;
    const wasTotal = watchTotal;
    watchTotal += 1;
    if (onActivityPage) watchFast += 1;
    if (link === "open" && (wasTotal === 0 || (onActivityPage && wasFast === 0))) {
      void loadJobs();
    }
    syncJobPoll();
    return () => {
      watchTotal = Math.max(0, watchTotal - 1);
      if (onActivityPage) watchFast = Math.max(0, watchFast - 1);
      syncJobPoll();
    };
  }, [link, onActivityPage]);

  useEffect(() => {
    syncJobPoll();
  }, [link, active, onActivityPage]);
}

export async function listImportFolders(path?: string): Promise<ImportFolderListing> {
  return api<ImportFolderListing>("/api/import/folders", {
    method: "POST",
    body: path ? { path } : {},
    timeout: 15_000,
  });
}

export async function previewImport(request: ImportSourceRequest): Promise<ImportPlan> {
  const data = await api<{ plan: ImportPlan }>("/api/import/preview", {
    method: "POST",
    body: request,
    timeout: 60_000,
  });
  return data.plan;
}

export async function startImport(
  request: ImportSourceRequest & { name: string; approval: string },
): Promise<string> {
  const data = await api<{ id: string }>("/api/import", {
    method: "POST",
    body: request,
    timeout: 30_000,
  });
  void loadJobs();
  return data.id;
}
