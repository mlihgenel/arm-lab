import { useEffect } from "react";
import { create } from "zustand";
import { api } from "../api/http";
import type { PanelStatus } from "../api/types.gen";
import { go, useRoute } from "../routes";
import { text } from "../text/en";
import { nextStep, type Step } from "./models";
import { loadJobs } from "./jobs";
import { dismiss, notify, usePanel } from "./panel";
import { sceneTitle } from "./scenes";

export const WHY = ["reach", "grip", "drop", "miss", "help", "other"] as const;
export type Why = (typeof WHY)[number];
export interface Item { n: number; model: string; place: number; seed: number | null }
/** One run. `worked` null: it does not count, the same try comes again. */
export interface Try {
  n: number; attempt: string; worked: boolean | null; why: Why | null; note: string | null; seconds: number | null;
  end: "time" | "stop" | "estop" | "problem" | null; seed: number | null; start_at?: [number, number] | null; auto: boolean; at: string;
}
export type Target = "real" | "sim" | "mock";
export interface Round {
  id: string; title: string; target: Target; by?: "person" | "exam"; created_at: string; closed_at: string | null; seconds: number; look_every_s: number;
  blind: boolean; scene: { name: string; scene_id: string; gripper_turn: number } | null;
  answer_ms?: number | null; job?: string | null; final?: boolean;
  max_speed?: number | null; joint_margin_deg?: number | null;
  start_area?: [[number, number], [number, number]] | null;
  training_exam_seeds?: Record<string, number | null> | null;
  models: string[]; names: Record<string, string>; places: number[]; plan: Item[]; tries: Try[];
}
export type AreaCounts = Record<string, { worked: number; total: number }>;
export interface Report {
  models: { model: string; worked: number; total: number; low: number; high: number; median_s: number | null; why: Partial<Record<Why, number>>; unseen?: { worked: number; total: number } | null }[];
  compare: { better: number[]; worse: number[]; same: number; other_place: number; p: number } | null;
  few: boolean; left: number;
  areas?: Record<string, AreaCounts> | null;
  fixed_start?: boolean;
}
/** `results`: per model; null while a blind round goes on. */
export interface RoundRow {
  id: string; title: string; target: Target; by?: "person" | "exam"; final?: boolean; created_at: string; closed_at: string | null; models: number;
  model_names?: string[] | null; done: number; total: number;
  results?: Record<string, { worked: number; total: number }> | null;
}

interface Rounds {
  rows: RoundRow[] | null; broken: string[]; failed: boolean;
  open: { id: string; round: Round | null; report: Report | null; problem: string };
  going: boolean; // the person did a step here: what moves no arm may now follow by itself
  safe: boolean; // the question before the first move was answered in this round
  runAll: boolean;
  stops: number; // how many stops there were when Run all began: one more ends it
}
const nothing: Rounds = { rows: null, broken: [], failed: false, open: { id: "", round: null, report: null, problem: "" }, going: false, safe: false, runAll: false, stops: 0 };
export const useRounds = create<Rounds>(() => nothing);
const { setState: set, getState: get } = useRounds;
export const resetRounds = () => set(nothing, true);
export const beginRunAll = () => set({ going: true, runAll: true, stops: usePanel.getState().status?.stops ?? 0 });
export const endRunAll = () => { if (get().runAll) set({ runAll: false }); };

export async function loadRounds() {
  try {
    const { rounds, broken } = await api<{ rounds: RoundRow[]; broken: string[] }>("/api/evaluations", { timeout: 15_000 });
    set({ rows: rounds, broken, failed: false });
  } catch { set({ failed: true }); }
}

type Answer = { round: Round; report: Report };
/** An answer for a round that is no longer open changes nothing. */
const keep = ({ round, report }: Answer) => {
  if (get().open.id !== round.id) return;
  set({ open: { id: round.id, round, report, problem: "" } });
  if (round.closed_at) endRunAll();
};
export async function loadRound(id: string) {
  if (get().open.id !== id) set({ open: { id, round: null, report: null, problem: "" }, going: false, safe: false, runAll: false });
  try { keep(await api<Answer>(`/api/evaluations/${encodeURIComponent(id)}`, { timeout: 15_000 })); } catch (error) {
    if (get().open.id === id && !get().open.round) set({ open: { id, round: null, report: null, problem: (error as Error).message } });
  }
}

/** The round of the address `#/run/round/<id>`. */
export function useRoundId(): string | null {
  const { page, parts } = useRoute();
  return page === "run" && parts[0] === "round" ? parts[1] ?? "" : null;
}
export function useReadRound(id: string) {
  const link = usePanel((panel) => panel.link);
  useEffect(() => { if (link === "open") void loadRound(id); }, [link, id]);
}

async function change(path: string, body: object = {}): Promise<boolean> {
  const { id } = get().open;
  try { keep(await api<Answer>(`/api/evaluations/${encodeURIComponent(id)}/${path}`, { method: "POST", body, timeout: 15_000 })); } catch (error) {
    notify({ text: (error as Error).message, source: "round" });
    await loadRound(id); // another tab may have answered
    return false;
  }
  dismiss(({ source }) => source === "round");
  return true;
}
export type Result = { worked: boolean | null; why?: Why; note?: string; auto?: boolean };
export const noteTry = (n: number, attempt: string, result: Result) => change("try", { n, attempt, ...result });
export const closeRound = () => change("close");

export interface NewRound { title: string; models: string[]; places: number[]; seconds: number; look_every_s: number; blind: boolean }
/** Opens the new round. The answer is why it was not made, or nothing. */
export async function makeRound(spec: NewRound): Promise<string> {
  try {
    const { round } = await api<Answer>("/api/evaluations", { method: "POST", body: spec, timeout: 15_000 });
    go(`run/round/${round.id}`);
    return "";
  } catch (error) { return (error as Error).message; }
}

export interface NewExam { models: string[]; scene: string; places: number; seconds?: number; look_every_s?: number; final?: boolean }
/** Queues an automatic simulated exam and opens its Activity page. Returns an error string, or "". */
export async function startExam(spec: NewExam): Promise<string> {
  try {
    const { id } = await api<{ id: string }>("/api/evaluations/exam", { method: "POST", body: spec, timeout: 30_000 });
    void loadJobs();
    notify({ tone: "ok", text: text.exam.started, source: "round" });
    go(`activity/${encodeURIComponent(id)}`);
    return "";
  } catch (error) { return (error as Error).message; }
}

/** What a model is called. A blind round tells its name only when it is over. */
export function label(round: Round, model: string): string {
  const number = text.round.model(round.models.indexOf(model) + 1);
  if (round.blind && !round.closed_at) return number;
  const name = round.names[model] ?? model;
  const twice = round.models.filter((one) => round.names[one] === name).length > 1;
  return round.blind || twice ? `${number} · ${name}` : name;
}
export const resultOf = (round: Round, n: number) => round.tries.find((one) => one.n === n && one.worked !== null) ?? null;
export const nextItem = (round: Round): Item | null => (round.closed_at ? null : round.plan.find(({ n }) => !resultOf(round, n)) ?? null);

/** The last run, when it was a try of this round and has no answer yet. */
export function pendingRun(round: Round, status: PanelStatus | null) {
  const policy = status?.policy;
  if (round.closed_at || !status || status.state === "POLICY" || !policy?.attempt || !policy.attempt_trial?.startsWith(`${round.id}/`)) return null;
  const n = Number(policy.attempt_trial.slice(round.id.length + 1));
  if (round.tries.some(({ attempt }) => attempt === policy.attempt) || !round.plan[n] || resultOf(round, n)) return null;
  return { n, attempt: policy.attempt, end: policy.attempt_end ?? null, seconds: policy.attempt_s ?? 0, message: policy.message ?? "" };
}

type SceneNow = Pick<PanelStatus, "sim_scene" | "sim_scene_id" | "sim_gripper_turn">;
/** Also one of the same name with something else in it. */
export const isOtherScene = (scene: NonNullable<Round["scene"]>, now: SceneNow) =>
  now.sim_scene !== scene.name || now.sim_gripper_turn !== scene.gripper_turn || (now.sim_scene_id ?? scene.scene_id) !== scene.scene_id;

/** Why a result would not belong to the others now; "" if it would. */
export function obstacle(round: Round, status: PanelStatus): string {
  const words = text.round;
  const here = status.sim ? "sim" : status.mock ? "mock" : "real";
  if (round.target !== here) return round.target === "sim" ? words.needsSim : round.target === "mock" ? words.needsMock : words.needsReal;
  const { scene } = round;
  if (!scene) return "";
  return isOtherScene(scene, status) ? words.otherScene(sceneTitle(scene.name), scene.gripper_turn) : "";
}

/** The steps of a free try, and one more in the simulation: put the object in the place of the try. */
export function roundStep(panel: Parameters<typeof nextStep>[0], rows: Parameters<typeof nextStep>[1]["rows"], round: Round, item: Item): Step {
  const step = nextStep(panel, { rows, seconds: round.seconds }, item.model);
  const { status } = panel;
  if (panel.link !== "open" || !status || ["running", "thinking", "moving"].includes(step.key)) return step;
  const places = step.key === "start" && round.target === "sim" && status.sim_seed !== item.seed;
  const next: Step = places ? { ...step, key: "place", label: text.run.steps.place } : step;
  const why = obstacle(round, status) || (rows && !rows.some(({ id }) => id === item.model) ? text.round.gone : "");
  return why ? { ...next, off: true, why } : next;
}

/** What ends Run all: anything but the arm at rest, on its way to the start, or driven by the model. */
export function runAllEnds(round: Round, { link, status }: { link: string; status: PanelStatus | null }): boolean {
  if (round.closed_at || link !== "open" || !status || !status.operator || status.worker_stale || status.transitioning) return true;
  if (!["IDLE", "PARKING", "POLICY"].includes(status.state) || status.policy?.state === "failed" || obstacle(round, status)) return true;
  const run = pendingRun(round, status);
  return run !== null && run.end !== "time";
}

/** While a round is open: a lost link, a stop or an emergency stop ends what goes on by itself. */
export function useWatchRound() {
  useEffect(() => {
    const stop = usePanel.subscribe((panel) => {
      const { open, runAll, going, safe, stops } = get();
      if (runAll && (!open.round || panel.status?.stops !== stops || runAllEnds(open.round, panel))) set({ runAll: false });
      if (panel.link !== "open" && (going || safe)) set({ going: false, safe: false });
    });
    return () => { stop(); set({ going: false, runAll: false }); };
  }, []);
}

/** One line for each run, for a spreadsheet. A text that a spreadsheet would run stays a text. */
export function csv(round: Round): string {
  const cell = (value: unknown) => {
    const raw = value === null || value === undefined ? "" : String(value);
    const safe = typeof value === "string" && /^[=+\-@\t\r]/.test(raw) ? `'${raw}` : raw;
    return /[",\n\r]/.test(safe) ? `"${safe.replaceAll('"', '""')}"` : safe;
  };
  const head = ["try", "model", "model_name", "place", "seed", "worked", "why", "note", "seconds", "end", "auto", "at"];
  const lines = [...round.tries].sort((a, b) => a.n - b.n).map((one) => {
    const item = round.plan[one.n]!;
    return [one.n + 1, item.model, round.names[item.model], item.place, one.seed, one.worked ?? "not counted", one.why, one.note, one.seconds, one.end, one.auto, one.at];
  });
  return `${[head, ...lines].map((line) => line.map(cell).join(",")).join("\r\n")}\r\n`;
}
