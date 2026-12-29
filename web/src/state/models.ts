import { useEffect } from "react";
import { create } from "zustand";
import { api } from "../api/http";
import type { PanelStatus } from "../api/types.gen";
import { useRoute } from "../routes";
import { text } from "../text/en";
import { refusal } from "./arm";
import { loadJobs } from "./jobs";
import { dismiss, notify, useDeviceReady, usePanel, useStatus } from "./panel";

/** A finished training whose model can drive the arm, or the practice model of the mock arm (no dataset). */
export interface Model {
  id: string; dataset: string | null; steps: number | null; finished_at: string | null;
  downloaded: boolean; problem: string | null; calibration_known: boolean; gripper_turn?: number | null;
  job: { id: string; state: string; progress: number | null; message: string } | null;
  tries: { id: string; worked: boolean; target?: string }[];
}
export const SECONDS = [1, 300] as const;
export const LOOKS = ["2.8", "1.5", "0.8"] as const; // seconds between two looks at the camera
export type Look = (typeof LOOKS)[number];

interface Models {
  rows: Model[] | null; // null: not read yet
  failed: boolean;
  reads: number; // answers and failures: each one plans the next reading of a download
  pick: string | null; // chosen in the list
  seconds: number | null; // null: what was typed is not in range
  look: Look;
  safe: boolean; // the question before the first move was answered for the loaded model
}
const nothing: Models = { rows: null, failed: false, reads: 0, pick: null, seconds: 25, look: LOOKS[0], safe: false };
export const useModels = create<Models>(() => nothing);
export const resetModels = () => useModels.setState(nothing, true);

const POLL_MS = 1000;
let newest = 0;
export async function loadModels() {
  const mine = ++newest;
  try {
    const { models } = await api<{ models: Model[] }>("/api/models", { timeout: 15_000 });
    if (mine === newest) useModels.setState(({ reads }) => ({ rows: models, failed: false, reads: reads + 1 }));
  } catch { if (mine === newest) useModels.setState(({ reads }) => ({ failed: true, reads: reads + 1 })); }
}
export const modelName = ({ dataset, steps, finished_at }: Model) => (dataset === null ? text.run.practice : text.run.model(dataset, steps ?? 0, finished_at));
/** Parts of a name in any order, small or capital letters. */
export const matches = (model: Model, wanted: string) => wanted.toLowerCase().split(/\s+/).every((part) => modelName(model).toLowerCase().includes(part));
export const downloading = ({ job }: Model) => ["queued", "running"].includes(job?.state ?? "");

/** Reads the models while the page is open, again and again while one is being downloaded. */
export function useReadModels() {
  const link = usePanel((panel) => panel.link), ready = useDeviceReady();
  const rows = useModels((models) => models.rows);
  const reads = useModels((models) => models.reads);
  const generation = useStatus((status) => status.generation, null); // other arms, or simulated ones: other models fit
  useEffect(() => { if (ready) void loadModels(); }, [ready, generation]);
  useEffect(() => {
    if (link !== "open" || !rows?.some(downloading)) return;
    const timer = setTimeout(() => void loadModels(), POLL_MS);
    return () => clearTimeout(timer);
  }, [link, rows, reads]);
}

/** The model of the address, else the one chosen before, the loaded one, or the newest. */
export function useChosen(): { id: string | null; row: Model | null } {
  const { page, parts } = useRoute();
  const rows = useModels((models) => models.rows);
  const pick = useModels((models) => models.pick);
  const held = useStatus((status) => status.policy?.model ?? null, null);
  const id = (page === "run" && parts[0] !== "round" ? parts[0] : null) ?? pick ?? held ?? rows?.[0]?.id ?? null;
  return { id, row: rows?.find((row) => row.id === id) ?? null };
}

/** Ask the agent for something about a model that moves no arm. True when it was done. */
export async function modelRequest(path: string, body: object = {}): Promise<boolean> {
  try { await api(`/api/models/${path}`, { method: "POST", body, timeout: 15_000 }); } catch (error) {
    notify({ text: (error as Error).message, source: "models" });
    return false;
  }
  dismiss(({ source }) => source === "models");
  if (path.endsWith("/download")) void loadJobs(); // it is a job: the menu counts it, and its end is told
  await loadModels();
  return true;
}

export type StepKey = keyof typeof text.run.steps;
/** `off`: not now. `why`: what is in the way, or went wrong before. */
export interface Step { key: StepKey; label: string; off: boolean; why: string }
type Panel = Pick<ReturnType<typeof usePanel.getState>, "link" | "status">;
export const policyOf = (status: PanelStatus | null, id: string | null) => (id && status?.policy?.model === id ? status.policy : null);

/** The next step on the way to a running model. Only `home` and `start` move the arm. */
export function nextStep(panel: Panel, { rows, seconds }: Pick<Models, "rows" | "seconds">, id: string | null): Step {
  const words = text.run;
  const { link, status } = panel;
  const step = (key: StepKey, why: string | null = "", off = Boolean(why)): Step => ({ key, label: words.steps[key], off, why: why ?? "" });
  if (link !== "open" || !status) return step("load", text.why.link);
  const { state } = status;
  if (state === "POLICY") return step(status.job.phase === "thinking" ? "thinking" : "running", "", true);
  if (state === "PARKING") return step("moving", "", true);
  const row = rows?.find((one) => one.id === id);
  if (!row) return step("load", rows && id ? words.gone : "", true);
  const barred = status.mode === "setup" ? text.why.setup : status.operator ? "" : text.why.control;
  if (!row.downloaded) {
    if (downloading(row)) return { ...step("downloading", "", true), label: words.downloading(row.job!.progress) };
    return step("download", barred || (["failed", "lost"].includes(row.job?.state ?? "") ? words.downloadFailed(row.job!.message) : ""), Boolean(barred));
  }
  if (row.problem) return step("load", row.problem);
  const policy = policyOf(status, id);
  if (policy?.state === "loading") return step("loading", "", true);
  if (policy?.state !== "ready") return step("load", barred || (policy?.state === "failed" ? words.failed(policy.message ?? "") : ""), Boolean(barred));
  if (state === "CONNECTING") return step("connecting", "", true);
  if (state === "DISCONNECTED" || state === "ERROR") return step("connect", refusal("connect", panel));
  const next = policy.at_start ? "start" : "home";
  const refused = refusal(next === "start" ? "policy_start" : "policy_home", panel);
  if (state !== "IDLE") return step(next, refused, true);
  if (policy.start_problem === "calibration") return step(next, words.calibration);
  if (next === "start" && policy.start_problem === "camera") return step(next, words.camera);
  if (next === "start" && seconds === null) return step(next, words.badSeconds(...SECONDS));
  return step(next, refused);
}

/** A model that is loaded again, or an agent that was away, asks again before the first move. */
export function useWatchModel() {
  useEffect(() => usePanel.subscribe(({ status, link }) => {
    if ((link !== "open" || status?.policy?.state !== "ready") && useModels.getState().safe) useModels.setState({ safe: false });
  }), []);
}
