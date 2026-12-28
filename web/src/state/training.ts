import { useEffect } from "react";
import { create } from "zustand";
import { api, ApiError } from "../api/http";
import { text } from "../text/en";
import { every } from "./every";
import { notify, usePanel, useSession } from "./panel";

/** One training as the agent last saw it. A time or cost that nobody knows is null. */
export interface Run {
  id: string; dataset: string; account: string; flavor: string; minutes: number; max_usd: string | null; state: string; message: string | null;
  url: string | null; step: number | null; steps: number; revision: string; output: string; output_url: string; output_state: string | null; output_revision: string | null;
  created_at: string; checked_at: string | null; check_error: string | null; finished_at: string | null; open: boolean;
  loss: number | null; loss_step: number | null; loss_broken: boolean; elapsed_s: number | null; left_s: number | null; late: boolean; cost: string | null;
  read_to: number | null; history_open: boolean | null; start: "scratch" | "resume" | "finetune"; parent_model: string | null; base_step: number;
  checkpoint_step: number | null; batch_size: number | null; dataset_repo: string; imported: boolean | null;
}
export interface Loss { step: number; time: number; loss: number | null; l1: number | null; lr: number | null }
export const MORE = ["grad", "epoch", "rate", "data_s", "step_s", "mem_gb"] as const;
export type More = { step: number } & Record<(typeof MORE)[number], number | null>;
export interface Metrics { points: Loss[]; spacing: number; first: number; steps: number; bad: number; more: More[]; has: string[] }
/** What Hugging Face holds of a model now. `error`: it could not be asked. */
export interface ModelNow { id: string; commit: string | null; finished: boolean; checkpoint_step: number | null; error: string }
export interface Hardware { name: string; title: string; usd_per_hour: string; available: boolean }
export interface Prices { hardware: Hardware[]; max_job_usd: string; defaults: Options }
export interface Options { steps: number; batch_size: number; flavor: string; minutes: number }
export interface Request { dataset?: string; dataset_id?: string; parent?: string; options: Partial<Options> }
export interface Plan {
  account: string; dataset: string; revision: string; episodes: number; frames: number; steps: number; base_step: number; batch_size: number; hardware: string;
  output: string; start: Run["start"]; parent_model: string | null; parent_revision: string | null; max_usd: string; minutes: number;
  local_changes: boolean; maybe_running?: string[]; approval: string;
}

interface Training {
  runs: Run[]; unknown: number;
  loaded: boolean; // the whole answer is here, also about other computers
  failed: boolean; reads: number;
  metrics: Record<string, Metrics & { news: string }>; metricsFailed: Record<string, boolean>;
  now: ModelNow | null; picked: string[];
}
const nothing: Training = { runs: [], unknown: 0, loaded: false, failed: false, reads: 0, metrics: {}, metricsFailed: {}, now: null, picked: [] };
export const useTraining = create<Training>(() => nothing);
const { setState: set, getState: get } = useTraining;
export const resetTraining = () => { newest++; asking.clear(); set(nothing, true); };

const URL = "/api/training";
export const ACTIVE = ["submitting", "submission_unknown", "scheduling", "running"];
export const isActive = ({ state }: Run) => ACTIVE.includes(state);
export const COMPARE = [2, 4] as const;
const [ACTIVE_MS, QUIET_MS] = [5000, 30_000];
// Hugging Face is asked while these wait: about 30 seconds for the list, longer for a start.
const [READ_MS, HUB_MS, START_MS] = [15_000, 90_000, 180_000];
const of = (id: string) => `${URL}/${encodeURIComponent(id)}`;

let newest = 0;
interface Listed { runs: Run[]; look: boolean; unknown: number }
/** The list as it is known here, then what Hugging Face says of the open ones (only for the tab in control).
 *  `look`: also for trainings of other computers. */
export async function loadTraining(look = true): Promise<void> {
  const mine = ++newest;
  const take = ({ runs, unknown }: Listed) => { if (mine === newest) set({ runs, unknown }); };
  try {
    const known = await api<Listed>(URL, { timeout: READ_MS });
    take(known);
    if (mine === newest && usePanel.getState().status?.operator && ((look && known.look) || known.runs.some(({ open }) => open))) {
      take(await api<Listed>(`${URL}/refresh`, { method: "POST", body: { look }, timeout: HUB_MS }));
    }
    if (mine === newest) set({ loaded: get().loaded || look || !known.look, failed: false, reads: get().reads + 1 });
  } catch { if (mine === newest) set({ failed: true, reads: get().reads + 1 }); }
}
/** Only what the agent knows itself: Hugging Face is not asked. A list that was asked for later wins. */
export async function loadKnownTraining(): Promise<void> {
  const mine = newest;
  try {
    const { runs } = await api<Listed>(URL, { timeout: READ_MS });
    if (mine === newest) set({ runs });
  } catch { /* the page shows its jobs all the same */ }
}
/** Reads the list while the page is open: often while a training runs, seldom after a failed check. */
export function useWatchTraining(look = true) {
  const { link, operator } = useSession();
  const often = useTraining(({ runs }) => runs.some(({ open }) => open) && !runs.some(({ open, check_error }) => open && check_error));
  useEffect(() => { if (link === "open") void loadTraining(look); }, [link, operator, look]);
  useEffect(() => (link === "open" ? every(often ? ACTIVE_MS : QUIET_MS, () => loadTraining(look)) : undefined), [link, often, look]);
}

const newsOf = (run: Run | null | undefined) => (run && run.loss_step !== null ? [run.loss_step, run.read_to, run.history_open].join() : "");
const asking = new Map<string, string>();
/** The numbers of a training, when there are more than what is here already. */
export async function loadMetrics(run: Run): Promise<void> {
  const { id } = run, news = newsOf(run);
  if (!news || get().metrics[id]?.news === news || asking.get(id) === news) return;
  asking.set(id, news);
  try {
    const answer = await api<Metrics>(`${of(id)}/metrics`, { timeout: READ_MS });
    if (asking.get(id) !== news) return;
    set(({ metrics, metricsFailed }) => ({ metrics: { ...metrics, [id]: { ...answer, news } }, metricsFailed: { ...metricsFailed, [id]: false } }));
  } catch { if (asking.get(id) === news) set(({ metricsFailed }) => ({ metricsFailed: { ...metricsFailed, [id]: true } })); }
  if (asking.get(id) === news) asking.delete(id);
}
/** Keeps the numbers of these trainings up to date; after a failure they are asked for with the next list. */
export function useReadMetrics(runs: Run[]) {
  const reads = useTraining((training) => training.reads);
  const news = runs.map((run) => `${run.id}:${newsOf(run)}`).join(" ");
  useEffect(() => { for (const run of get().runs) if (news.includes(`${run.id}:`)) void loadMetrics(run); }, [news, reads]);
}

/** What Hugging Face holds of the model of this training now: the list may be older. */
export async function loadModelNow(id: string): Promise<void> {
  if (get().now?.id !== id) set({ now: null });
  const mine = ++looks;
  let now: ModelNow;
  try { now = { error: "", ...(await api<{ model: Omit<ModelNow, "error"> }>(`${of(id)}/model`, { timeout: HUB_MS })).model }; } catch (error) {
    now = { id, commit: null, finished: false, checkpoint_step: null, error: (error as Error).message };
  }
  if (mine === looks) set({ now });
}
let looks = 0;
export function useModelNow(id: string | null) {
  const link = usePanel((panel) => panel.link);
  useEffect(() => { set({ now: null }); }, [id]); // seen on an earlier page; a lost connection alone keeps it, and so an open form
  useEffect(() => { if (id && link === "open") void loadModelNow(id); }, [id, link]);
}

export function togglePicked(id: string) {
  const { picked } = get();
  set({ picked: picked.includes(id) ? picked.filter((one) => one !== id) : picked.length < COMPARE[1] ? [...picked, id] : picked });
}
export const clearPicked = () => set({ picked: [] });

export const readPrices = () => api<Prices>(`${URL}/hardware`, { timeout: HUB_MS });
export const previewTraining = async (request: Request) => (await api<{ plan: Plan }>(`${URL}/preview`, { method: "POST", body: request, timeout: HUB_MS })).plan;

/** `again`: what was approved has changed, so nothing was started. */
export type Started = { run: Run } | { why: string; again: boolean };
/** Starts one paid training. It is never sent twice: without an answer it may have started. */
/** `card`: of the chat, which is paid for only once. */
export async function startTraining(request: Request, approval: string, card?: { chat: string; id: string }): Promise<Started> {
  try {
    const { run } = await api<{ run: Run }>(`${URL}/start`, { method: "POST", body: { ...request, approval, card }, timeout: START_MS });
    set(({ runs }) => ({ runs: [run, ...runs.filter(({ id }) => id !== run.id)] }));
    return { run };
  } catch (error) {
    const { status, message, review } = error as ApiError;
    if (!status) return { why: text.training.start.noAnswer, again: false };
    return { why: status === 500 ? message : text.training.start.refused(message), again: review }; // 500: it may be running
  } finally { void loadTraining(); }
}
export async function stopTraining(id: string): Promise<void> {
  try { await api(`${of(id)}/cancel`, { method: "POST", body: {}, timeout: HUB_MS }); } catch (error) {
    notify({ text: text.training.stopFailed((error as Error).message), source: "training" });
  }
  await loadTraining();
}
export const readLog = async (id: string) => (await api<{ log: string }>(`${of(id)}/log`, { timeout: HUB_MS })).log;
