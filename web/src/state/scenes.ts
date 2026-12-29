import { useEffect } from "react";
import { create } from "zustand";
import { api } from "../api/http";
import type { PanelStatus } from "../api/types.gen";
import { text } from "../text/en";
import { every } from "./every";
import { loadJobs } from "./jobs";
import { notify, usePanel, useStatus } from "./panel";

export interface Problem { code: string; object: string | null; message: string; blocking: boolean }
/** A row of `GET /api/scenes`. `check`: what the last check of this version said. `made_by`: the AI app that saved it. */
export interface SceneRow {
  name: string; title: string; task: string; builtin: boolean; revision: string | null; problem: string | null;
  modified: number | null; made_by: string | null; check: { ok: boolean; problems: Problem[] } | null;
}
const CHECK_MS = 130_000; // the agent gives up after 120 s

const empty = { rows: [] as SceneRow[], known: false, failed: "", checking: null as string | null };
const useStore = create<typeof empty>(() => empty);
const tried = new Set<string>(); // versions that Record had checked
export const resetScenes = () => { tried.clear(); useStore.setState(empty); };

export async function loadScenes() {
  try {
    const { scenes } = await api<{ scenes?: SceneRow[] }>("/api/scenes");
    if (Array.isArray(scenes)) useStore.setState({ rows: scenes, known: true, failed: "" });
  } catch (error) { useStore.setState({ failed: (error as Error).message }); } // the built-in scenes are known without it
}

/** The simulated scenes. A person can put a file there at any time, so the list is read again when a
 *  scene can be chosen, when the person comes back to this window, and every few seconds: an AI app may
 *  save one. `always`: with a real arm too. */
export function useScenes(always = false): SceneRow[] {
  const sim = useStatus((status) => status.sim, false) || always;
  const choosing = useStatus((status) => status.state === "DISCONNECTED", false);
  const open = usePanel((panel) => panel.link === "open");
  useEffect(() => {
    if (!sim || !open) return;
    const again = () => void loadScenes();
    again();
    addEventListener("focus", again);
    const stop = every(5000, loadScenes);
    return () => { removeEventListener("focus", again); stop(); };
  }, [sim, open, choosing]);
  return useStore((store) => store.rows);
}
export const sceneNames = () => useStore.getState().rows.map(({ name }) => name);

/** Where this browser keeps the changes of a scene that are not saved. */
export const draftKey = (name: string) => `armlab.scene.${name}`;
export function forgetDraft(name: string) { try { localStorage.removeItem(draftKey(name)); } catch { /* storage unavailable */ } }
export function hasDraft(name: string) { try { return localStorage.getItem(draftKey(name)) !== null; } catch { return false; } }

export const useSceneList = () => useStore();
/** What a person calls the scene. */
export const sceneTitle = (name: string, rows = useStore.getState().rows) =>
  text.sim.scenes[name] ?? (rows.find((row) => row.name === name)?.title || name);
export const problemText = ({ object, message }: Problem) => (object ? `${object}: ${message}` : message);

/** Do something with a scene and read the list again. A refusal is shown. */
async function change(work: () => Promise<unknown>): Promise<boolean> {
  let done = true;
  try { await work(); } catch (error) {
    done = false;
    notify({ text: (error as Error).message, source: "scenes" });
  }
  await loadScenes();
  return done;
}
const post = (name: string, what: string) => api(`/api/scenes/${encodeURIComponent(name)}/${what}`, { method: "POST" });
export const copyScene = (name: string) => change(() => post(name, "copy"));
export const trashScene = (name: string) => change(async () => { await post(name, "trash"); forgetDraft(name); });

export type Variation = "place" | "look" | "all";
/** Have a job make a new dataset of a scene. Throws what the agent says against it. */
export async function makeEpisodes(asked: { name: string; scene: string; episodes: number; variation: Variation }) {
  await api("/api/sim/episodes", { method: "POST", body: asked, timeout: 30_000 });
  void loadJobs();
}

/** What a check found. `picture`: what the second camera sees, a JPEG in base64. */
export interface Report { ok: boolean; problems: Problem[]; picture?: string | null }
/** Try the stored version, or a draft, in a simulation of its own. The agent keeps the answer. */
export async function checkScene(name: string, draft?: unknown): Promise<Report | null> {
  if (useStore.getState().checking) return null;
  useStore.setState({ checking: name });
  let report: Report | null = null;
  await change(async () => {
    const scene = draft ?? (await api<{ scene: unknown }>(`/api/scenes/${encodeURIComponent(name)}`)).scene;
    report = (await api<{ report: Report }>("/api/scenes/check", { method: "POST", body: { scene }, timeout: CHECK_MS })).report;
  });
  useStore.setState({ checking: null });
  return report;
}

/** The scene that is simulated, if its file is still that version. The agent tells a version only
 *  for a scene of the user. */
const running = (status: PanelStatus | null, rows: SceneRow[]) =>
  (status?.sim ? rows.find(({ name, revision }) => name === status.sim_scene && revision !== null && revision === status.sim_scene_revision) : undefined);

/** Why nothing is recorded in this scene: its check found that the task cannot be done. */
export function sceneFailure(status: PanelStatus | null, rows: SceneRow[]): { name: string; why: string } | null {
  const row = running(status, rows);
  const worst = row?.check && !row.check.ok ? row.check.problems.find(({ blocking }) => blocking) : undefined;
  return row?.check && !row.check.ok ? { name: row.name, why: worst ? problemText(worst) : "" } : null;
}
export const useSceneFailure = () => {
  const rows = useStore((store) => store.rows);
  const status = usePanel((panel) => panel.status);
  return sceneFailure(status, rows);
};

/** Has the simulated scene checked, once for each version, when nobody did. Not while the arm records,
 *  plays or runs a model: the check needs the computer too. */
const CALM = ["DISCONNECTED", "IDLE", "TELEOP"];
export function useCheckedScene() {
  const rows = useStore((store) => store.rows);
  const row = usePanel((panel) => (panel.link === "open" && panel.status?.operator && CALM.includes(panel.status.state) ? running(panel.status, rows) : undefined));
  const revision = row && !row.check ? row.revision : null;
  const name = row?.name;
  const busy = useStore((store) => store.checking !== null);
  useEffect(() => {
    if (busy || !revision || !name || tried.has(revision)) return;
    tried.add(revision);
    void checkScene(name);
  }, [busy, name, revision]);
}
