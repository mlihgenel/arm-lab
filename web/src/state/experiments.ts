import { useEffect } from "react";
import { create } from "zustand";
import { api, ApiError } from "../api/http";
import { parseRoute } from "../routes";
import { text } from "../text/en";
import type { Card, KeptChat } from "./chat";
import { every } from "./every";
import { dismiss, notify, usePanel } from "./panel";
import type { Report } from "./rounds";

export type ExperimentState = "planned" | "working" | "waiting_job" | "waiting_person" | "paused" | "ended";
type End = "reached" | "not_reached" | "stopped";
export interface ExperimentRow { id: string; state: ExperimentState; goal: string; by: string; created_at: number; started_at: number | null; ended_at: number | null; end: End | null; paused: string | null }
export interface ExperimentStep {
  n: number; kind: "episodes" | "merge" | "training" | "exam" | "final_exam"; state: "asked" | "running" | "done" | "failed" | "declined";
  began_at: number; ended_at: number | null; episodes: number | null; made: number | null; card: string | null; chat: string | null; job: string | null;
  dataset: string | null; training: string | null; why: string | null; // `why`: the words of the assistant. `result`: of the code.
  result: { tries?: number; round?: string; scores?: Record<string, [number, number]>; model?: string | null; [more: string]: unknown } | null;
}
/** Times are in seconds. `paid`: dollars for the answers of the assistant. */
export interface Experiment extends ExperimentRow {
  scene: { name: string; scene_id: string; gripper_turn: number }; measure: { places: number; wanted: number };
  limits: { episodes: number; trainings: number; usd: number; days: number }; left: { episodes: number; trainings: number; usd: number };
  steps: ExperimentStep[]; notes: { at: number; by: string; text: string }[]; best: { model: string; worked: number; total: number; round: string | null } | null;
  paid: number; names: Record<string, string>;
}

interface Experiments {
  rows: ExperimentRow[] | null; unreadable: string[]; failed: string;
  known: Record<string, Experiment>; problem: Record<string, string>; // by id; "gone": there is none
  cards: Record<string, Card | null>; // of the steps that wait for a person; null: it cannot be read
  reports: Record<string, Report>; // of tests that are over
  doing: string; why: Record<string, string>;
}
const nothing: Experiments = { rows: null, unreadable: [], failed: "", known: {}, problem: {}, cards: {}, reports: {}, doing: "", why: {} };
export const useExperiments = create<Experiments>(() => nothing);
const { setState: set, getState: get } = useExperiments;
export const resetExperiments = () => { told.clear(); set(nothing, true); };

const URL = "/api/experiments";
const of = (id: string) => `${URL}/${encodeURIComponent(id)}`;
const [READ_MS, OFTEN_MS, SELDOM_MS, LIST_MS] = [15_000, 3000, 15_000, 30_000];
export const cardName = ({ chat, card }: Pick<ExperimentStep, "chat" | "card">) => `${chat}/${card}`;

export async function loadExperiments(): Promise<void> {
  try {
    const { experiments, unreadable } = await api<{ experiments: ExperimentRow[]; unreadable: string[] }>(URL, { timeout: READ_MS });
    set({ rows: experiments, unreadable, failed: "" });
  } catch (error) { set({ failed: (error as Error).message }); }
}

let reading = 0;
function take(one: Experiment) {
  const { known, problem, rows } = get();
  set({ known: { ...known, [one.id]: one }, problem: { ...problem, [one.id]: "" }, rows: rows?.map((row) => (row.id === one.id ? { ...row, state: one.state, end: one.end, paused: one.paused, ended_at: one.ended_at } : row)) ?? null });
  void loadWaiting(one);
  void loadReport(one);
}
export async function loadExperiment(id: string): Promise<void> {
  const mine = ++reading;
  try {
    const { experiment } = await api<{ experiment: Experiment }>(of(id), { timeout: READ_MS });
    if (mine === reading) take(experiment);
  } catch (error) {
    const { status, message } = error as ApiError;
    if (mine === reading) set({ problem: { ...get().problem, [id]: status === 404 ? "gone" : message } });
  }
}
/** The card of a training that waits: its price is approved with it. */
async function loadWaiting({ steps }: Experiment) {
  const step = steps.find(({ state, chat, card }) => state === "asked" && chat && card);
  if (!step) return;
  let card: Card | null;
  try { card = (await api<KeptChat>(`/api/chat/${encodeURIComponent(step.chat!)}`, { timeout: READ_MS })).cards[step.card!] ?? null; } catch (error) {
    if ((error as ApiError).status !== 404) return; // asked again with the next reading
    card = null;
  }
  set({ cards: { ...get().cards, [cardName(step)]: card } });
}
/** The test that says where the model works: the last one when there was one. */
export const lastTest = ({ steps }: Experiment) => steps.findLast(({ kind, state }) => kind === "final_exam" && state === "done");
export const telling = (one: Experiment) => lastTest(one)?.result?.round ?? one.best?.round ?? null;
async function loadReport(one: Experiment) {
  const round = telling(one);
  if (!round || get().reports[round]) return;
  try {
    const { report } = await api<{ report: Report }>(`/api/evaluations/${encodeURIComponent(round)}`, { timeout: READ_MS });
    set({ reports: { ...get().reports, [round]: report } });
  } catch { /* asked again with the next reading */ }
}

/** What a person does with one. */
export async function changeExperiment(id: string, what: "start" | "pause" | "go_on" | "end"): Promise<void> {
  if (get().doing) return;
  set({ doing: what, why: { ...get().why, [id]: "" } });
  try {
    const { experiment } = await api<{ experiment: Experiment }>(`${of(id)}/${what}`, { method: "POST", body: {}, timeout: READ_MS });
    reading++; // a reading of before says less
    take(experiment);
  } catch (error) {
    set({ why: { ...get().why, [id]: (error as Error).message } });
    void loadExperiment(id);
  }
  set({ doing: "" });
}
/** Of a damaged record: its file stays, under another name. */
export async function putAside(id: string): Promise<void> {
  if (get().doing) return;
  set({ doing: "put_aside", why: { ...get().why, [id]: "" } });
  try { await api(`${of(id)}/put_aside`, { method: "POST", body: {}, timeout: READ_MS }); } catch (error) { set({ why: { ...get().why, [id]: (error as Error).message } }); }
  await loadExperiments();
  set({ doing: "" });
}
/** "Not now" to a training that is a step. */
export async function declineStep(id: string, { chat, card }: ExperimentStep): Promise<void> {
  if (get().doing) return;
  set({ doing: "decline", why: { ...get().why, [id]: "" } });
  try {
    await api(`/api/chat/${encodeURIComponent(chat!)}/cards/${encodeURIComponent(card!)}`, { method: "POST", body: { outcome: "declined" }, timeout: READ_MS });
  } catch (error) { set({ why: { ...get().why, [id]: (error as Error).message } }); }
  await loadExperiment(id);
  set({ doing: "" });
}

export function useWatchExperiment(id: string | null): void {
  const link = usePanel((panel) => panel.link);
  const often = useExperiments(({ known }) => ["working", "waiting_job"].includes(known[id ?? ""]?.state ?? ""));
  useEffect(() => { if (id && link === "open") void loadExperiment(id); }, [id, link]);
  useEffect(() => (id && link === "open" ? every(often ? OFTEN_MS : SELDOM_MS, () => loadExperiment(id)) : undefined), [id, link, often]);
}

const told = new Map<string, string>(); // how each one was at the last look
function tell(rows: ExperimentRow[]) {
  const { page, parts } = parseRoute(location.hash), open = page === "training" && parts[0] === "experiments";
  for (const { id, goal, state, end, paused } of rows) {
    const before = told.get(id), now = [state, end, paused].join(), source = `experiment ${id}`;
    if (before === now) continue;
    told.set(id, now);
    dismiss((notice) => notice.source === source);
    if (open) continue; // seen there
    const { news, paused: why } = text.experiments;
    if (state === "waiting_person") notify({ tone: "ok", sticky: true, source, text: news.waiting_person(goal) });
    if (state === "paused" && paused !== "stopped") notify({ sticky: true, source, text: news.paused(goal, why[paused!]?.[0] ?? "") });
    if (before !== undefined && (end === "reached" || end === "not_reached")) notify({ tone: "ok", sticky: true, source, text: news[end](goal) });
  }
}
/** Says on every page that an experiment waits for the person, paused by itself or is over. */
export function watchExperiments(): () => void {
  const look = async () => { await loadExperiments(); if (!get().failed) tell(get().rows ?? []); };
  void look();
  return every(LIST_MS, look);
}
export function useWatchExperiments(): void {
  const link = usePanel((panel) => panel.link);
  useEffect(() => (link === "open" ? watchExperiments() : undefined), [link]);
}
