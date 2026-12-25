import { create } from "zustand";
import { api } from "../api/http";
import { text } from "../text/en";
import { blockedWhy } from "./datasetRules";
import { submitJob } from "./jobs";
import { usePanel } from "./panel";
import { loadDatasets, useRecording, type Dataset } from "./recording";

export * from "./datasetRules";

export interface DatasetSummary {
  datasets: number;
  episodes: number;
  seconds: number;
  bytes: number;
  by_source: { real: number; sim: number; mock: number; unknown: number };
  attention: string[];
  tasks: { text: string; episodes: number }[];
  pending: number;
}

export interface MergePlan {
  ok: boolean;
  episodes: number;
  frames: number;
  bytes: number;
  by_source: Record<string, number>;
  summary: string;
  blockers: string[];
  problems: string[];
  warnings: string[];
  ask: string[];
}

interface DatasetsStore {
  summary: DatasetSummary | null;
  summaryError: boolean;
  hubPending: Record<string, boolean>;
  hubErrors: Record<string, string>;
  selectedIds: string[];
  mergeSources: Record<string, "real" | "sim">;
  mergeAsked: string[];
  mergePlan: MergePlan | null;
  mergePlanIds: string[];
  mergeChecking: boolean;
  mergeError: string;
  mergeJobId: string | null;
  mergeJobName: string;
}

const empty: DatasetsStore = {
  summary: null,
  summaryError: false,
  hubPending: {},
  hubErrors: {},
  selectedIds: [],
  mergeSources: {},
  mergeAsked: [],
  mergePlan: null,
  mergePlanIds: [],
  mergeChecking: false,
  mergeError: "",
  mergeJobId: null,
  mergeJobName: "",
};

export const useDatasets = create<DatasetsStore>(() => empty);

let summaryAsk = 0;
let mergeAsk = 0;
const hubAsk: Record<string, number> = {};

export function resetDatasetsState() {
  summaryAsk++;
  mergeAsk++;
  for (const k of Object.keys(hubAsk)) delete hubAsk[k];
  useDatasets.setState(empty, true);
}

export async function loadSummary(): Promise<DatasetSummary | null> {
  const mine = ++summaryAsk;
  try {
    const summary = await api<DatasetSummary>("/api/datasets/summary", { timeout: 15_000 });
    if (mine !== summaryAsk) return useDatasets.getState().summary;
    useDatasets.setState({ summary, summaryError: false });
    return summary;
  } catch {
    if (mine === summaryAsk) useDatasets.setState({ summaryError: true });
    return useDatasets.getState().summary;
  }
}

export async function refreshDatasetsAndSummary(): Promise<void> {
  await Promise.all([loadDatasets(), loadSummary()]);
}

export async function checkDatasetHub(row: Dataset): Promise<void> {
  const id = row.dataset_id;
  if (useDatasets.getState().hubPending[id]) return;
  const mine = (hubAsk[id] ?? 0) + 1;
  hubAsk[id] = mine;
  useDatasets.setState((s) => ({
    hubPending: { ...s.hubPending, [id]: true },
    hubErrors: { ...s.hubErrors, [id]: "" },
  }));
  try {
    const encoded = row.name.split("/").map(encodeURIComponent).join("/");
    const check = await api<{ state: string; checked_at: string; detail?: string | null }>(
      `/api/datasets/${encoded}/hub-check?dataset_id=${encodeURIComponent(id)}`,
      { method: "POST", timeout: 30_000 },
    );
    if (hubAsk[id] !== mine) return;
    useRecording.setState((r) => ({
      datasets: r.datasets.map((d) => (d.dataset_id === id ? { ...d, hub_state: check } : d)),
    }));
  } catch (error) {
    if (hubAsk[id] !== mine) return;
    useDatasets.setState((s) => ({
      hubErrors: { ...s.hubErrors, [id]: (error as Error).message || text.datasets.detail.remoteStates.unreachable! },
    }));
  } finally {
    if (hubAsk[id] === mine) {
      useDatasets.setState((s) => {
        const next = { ...s.hubPending };
        delete next[id];
        return { hubPending: next };
      });
    }
  }
}

export async function deleteDataset(row: Dataset): Promise<void> {
  await api(`/api/datasets/${encodeURIComponent(row.name)}/delete?dataset_id=${encodeURIComponent(row.dataset_id)}`, {
    method: "POST",
    timeout: 15_000,
  });
  const state = useDatasets.getState();
  if (state.selectedIds.includes(row.dataset_id)) {
    const kept = state.selectedIds.filter((id) => id !== row.dataset_id);
    const nextSources: Record<string, "real" | "sim"> = {};
    for (const id of kept) {
      if (state.mergeSources[id]) nextSources[id] = state.mergeSources[id];
    }
    mergeAsk++;
    useDatasets.setState({
      selectedIds: kept,
      mergeSources: nextSources,
      mergeAsked: [],
      mergePlan: null,
      mergePlanIds: [],
      mergeChecking: false,
      mergeError: "",
    });
  }
  await refreshDatasetsAndSummary();
}

export async function loadReplay(row: Dataset, episode: number): Promise<void> {
  await api("/api/replay/load", {
    method: "POST",
    body: { dataset: row.name, dataset_id: row.dataset_id, episode },
    timeout: 15_000,
  });
}

function mergePayload(ids: string[], sources: Record<string, "real" | "sim">) {
  const rows = useRecording.getState().datasets;
  return ids
    .map((id) => rows.find((d) => d.dataset_id === id))
    .filter((d): d is Dataset => Boolean(d))
    .map((d) => ({
      name: d.name,
      dataset_id: d.dataset_id,
      ...(sources[d.dataset_id] ? { source: sources[d.dataset_id] } : {}),
    }));
}

export function syncMergeSelection(datasets: Dataset[]) {
  const { selectedIds, mergeSources } = useDatasets.getState();
  if (!selectedIds.length) return;
  const usable = new Set(datasets.filter((d) => !blockedWhy(d)).map((d) => d.dataset_id));
  const kept = selectedIds.filter((id) => usable.has(id));
  if (kept.length === selectedIds.length) return;
  const nextSources: Record<string, "real" | "sim"> = {};
  for (const id of kept) {
    if (mergeSources[id]) nextSources[id] = mergeSources[id];
  }
  mergeAsk++;
  useDatasets.setState({
    selectedIds: kept,
    mergeSources: nextSources,
    mergeAsked: [],
    mergePlan: null,
    mergePlanIds: [],
    mergeChecking: false,
    mergeError: "",
  });
}

useRecording.subscribe((state, prev) => {
  if (state.datasets !== prev.datasets) syncMergeSelection(state.datasets);
});

export function clearMergeSelection() {
  mergeAsk++;
  useDatasets.setState({
    selectedIds: [],
    mergeSources: {},
    mergeAsked: [],
    mergePlan: null,
    mergePlanIds: [],
    mergeChecking: false,
    mergeError: "",
  });
}

export function toggleMergeSelection(id: string) {
  const row = useRecording.getState().datasets.find((d) => d.dataset_id === id);
  if (!row) return;
  const { selectedIds, mergeSources } = useDatasets.getState();
  const nextIds = selectedIds.includes(id)
    ? selectedIds.filter((other) => other !== id)
    : blockedWhy(row) ? selectedIds : [...selectedIds, id];
  if (nextIds.length === selectedIds.length) return;
  const nextSources: Record<string, "real" | "sim"> = {};
  for (const kept of nextIds) {
    if (mergeSources[kept]) nextSources[kept] = mergeSources[kept];
  }
  mergeAsk++;
  useDatasets.setState({
    selectedIds: nextIds,
    mergeSources: nextSources,
    mergeAsked: [],
    mergePlan: null,
    mergePlanIds: [],
    mergeChecking: false,
    mergeError: "",
  });
  if (nextIds.length >= 2 && usePanel.getState().status?.operator) {
    void checkMergeNow();
  }
}

export function setMergeSource(id: string, source: "real" | "sim") {
  mergeAsk++;
  useDatasets.setState((s) => ({
    mergeSources: { ...s.mergeSources, [id]: source },
    mergePlan: null,
    mergePlanIds: [],
    mergeChecking: false,
    mergeError: "",
  }));
  if (useDatasets.getState().selectedIds.length >= 2 && usePanel.getState().status?.operator) {
    void checkMergeNow();
  }
}

export async function checkMergeNow(): Promise<void> {
  const { selectedIds, mergeSources } = useDatasets.getState();
  const checkedIds = [...selectedIds];
  if (checkedIds.length < 2) return;
  const payload = mergePayload(checkedIds, mergeSources);
  if (payload.length !== checkedIds.length) return;
  const mine = ++mergeAsk;
  useDatasets.setState({ mergeChecking: true, mergeError: "", mergePlan: null, mergePlanIds: [] });
  try {
    const data = await api<{ plan: MergePlan }>("/api/datasets/merge/check", {
      method: "POST",
      body: { datasets: payload },
      timeout: 60_000,
    });
    if (mine !== mergeAsk) return;
    const current = useDatasets.getState().selectedIds;
    if (current.length !== checkedIds.length || current.some((id, idx) => id !== checkedIds[idx])) return;
    const plan = data.plan;
    const asked = checkedIds.filter((id) => plan.ask.includes(id) || Boolean(mergeSources[id]));
    useDatasets.setState({
      mergePlan: plan,
      mergePlanIds: checkedIds,
      mergeAsked: asked,
      mergeChecking: false,
      mergeError: "",
    });
  } catch (error) {
    if (mine !== mergeAsk) return;
    useDatasets.setState({ mergePlan: null, mergePlanIds: [], mergeChecking: false, mergeError: (error as Error).message });
  }
}

export async function startMerge(name: string): Promise<string> {
  const { selectedIds, mergePlan, mergePlanIds, mergeSources } = useDatasets.getState();
  const payload = mergePayload(selectedIds, mergeSources);
  const matches =
    Boolean(mergePlan?.ok)
    && mergePlanIds.length === selectedIds.length
    && mergePlanIds.every((id, idx) => id === selectedIds[idx])
    && payload.length === selectedIds.length
    && payload.every((item, idx) => item.dataset_id === selectedIds[idx]);
  if (!matches) {
    throw new Error(text.datasets.merge.unchecked);
  }
  const id = await submitJob("merge_datasets", name, undefined, { datasets: payload });
  clearMergeSelection();
  useDatasets.setState({ mergeJobId: id, mergeJobName: name });
  return id;
}

export function clearTrackedMergeJob() {
  useDatasets.setState({ mergeJobId: null, mergeJobName: "" });
}
