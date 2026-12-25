import { create } from "zustand";
import { api } from "../api/http";

export const JOB_ACTIVE = ["queued", "running"] as const;

export interface JobRow {
  id: string;
  kind: string;
  dataset: string | null;
  state: string;
  progress: number | null;
  phase: string | null;
  message: string | null;
  revision?: string | null;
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
