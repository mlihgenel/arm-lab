import { create } from "zustand";
import { api, ApiError } from "../api/http";
import { text } from "../text/en";
import { usePanel } from "./panel";

export interface Check { id: string; status: string; name: string; detail: string; fix?: string | null }
export interface Doctor { ok: boolean; failed: number; warnings: number; checks: Check[] }
interface Answer { report: Doctor | null; age_s: number | null; retry_after_s: number; error: string | null }
interface State { report: Doctor | null; at: number | null; generation: number | null; busy: boolean; error: string; missing: boolean }
const nothing: State = { report: null, at: null, generation: null, busy: false, error: "", missing: false };
export const useDoctor = create<State>(() => nothing);
export const resetDoctor = () => useDoctor.setState(nothing);
const CHECK_MS = 60_000;
const device = () => usePanel.getState().status?.generation ?? null;

/** Reads the last installation checks; `run` makes new ones, which the agent does at most every 30 s. */
export async function loadDoctor(run = false) {
  const { setState: set, getState: get } = useDoctor;
  if (get().busy) return;
  const generation = device();
  set({ ...(get().generation === generation ? {} : nothing), generation, busy: true, error: "" });
  try {
    const { report, age_s, error } = await api<Answer>("/api/doctor", { method: run ? "POST" : "GET", timeout: CHECK_MS });
    if (device() === generation) set({ report, at: age_s === null ? null : performance.now() - age_s * 1000, error: error ?? "", missing: false });
  } catch (error) {
    const missing = (error as ApiError).status === 404;
    if (device() === generation) set(missing ? { missing, report: null } : { error: text.diagnostics.checks.failed });
  } finally {
    set({ busy: false });
    if (device() !== generation && device() !== null) void loadDoctor(); // another device came meanwhile
  }
}
/** The checks of this device; those of another one say nothing. */
export const doctorOf = ({ report, generation }: State, now: number | null | undefined) => (generation === now ? report : null);
