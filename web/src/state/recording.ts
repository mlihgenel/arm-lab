import { useEffect } from "react";
import { create } from "zustand";
import { send } from "../api/commands";
import { api } from "../api/http";
import type { CommandType, PanelStatus } from "../api/types.gen";
import { command, dismissCommand } from "./arm";
import type { Config } from "./config";
import { usePanel } from "./panel";

type Job = PanelStatus["job"];
export type Take = NonNullable<Job["last_episode"]>;
/** `null`: what was typed is not a number in range. */
export interface RecordForm {
  dataset: string; task: string; episodes: number | null; episode_s: number | null; countdown_s: number | null;
  only_successes: boolean; review: boolean; append: boolean; dataset_id?: string;
}
export interface TimingEpisode {
  index: number;
  frames?: number | null;
  dup_frames?: number | null;
  missing?: number | null;
  realtime_factor?: number | null;
}
export interface MergedSource {
  name: string | null;
  source: string | null;
  episodes: number;
}
export interface DatasetHubState {
  state: string;
  checked_at: string;
  detail?: string | null;
}
export interface DatasetImportInfo {
  source?: string;
  repo_id?: string | null;
  revision?: string | null;
  at?: string | null;
}
export interface Dataset {
  name: string;
  dataset_id: string;
  root_kind?: string;
  recording_status?: string | null;
  source?: string | null;
  task?: string | null;
  episodes?: number | null;
  frames?: number | null;
  fps?: number | null;
  cameras?: string[];
  created_at?: string | null;
  path?: string;
  sim_scene?: string | null;
  linked?: boolean;
  imported?: DatasetImportInfo | null;
  merged?: { sources: MergedSource[]; by_source: Record<string, number> } | null;
  problems?: string[];
  warnings?: string[];
  timing_problems?: number;
  timing_episodes?: TimingEpisode[];
  successes?: { known: number; in_bin: number } | null;
  hub?: string | null;
  hub_revision?: string | null;
  revision_status?: string | null;
  hub_state?: DatasetHubState | null;
  calibration_ok?: boolean | null;
}

const GOAL_KEY = "armlab.recordGoal";
/** What the last recording set out to do: a dataset with this many episodes. */
export interface Goal { dataset: string; episodes: number }
function loadGoal(): Goal | null {
  try {
    const { dataset, episodes } = JSON.parse(localStorage.getItem(GOAL_KEY) ?? "{}") ?? {};
    return typeof dataset === "string" && Number.isInteger(episodes) ? { dataset, episodes } : null;
  } catch { return null; }
}
function setGoal(goal: Goal) {
  useRecording.setState({ goal });
  try { localStorage.setItem(GOAL_KEY, JSON.stringify(goal)); } catch { /* unavailable */ }
}
const KEY = "armlab.recordForm"; // the panel at / keeps the same form there
export const LIMITS = { episodes: [1, 500], episode_s: [1, 600], countdown_s: [0, 10] } as const;
const NAME = /^[a-z0-9][a-z0-9_-]{0,63}$/;
export const TASK_LENGTH = 200;

function freshName(taken: string[] = []) {
  const now = new Date();
  const first = `${now.getFullYear()}${String(now.getMonth() + 1).padStart(2, "0")}${String(now.getDate()).padStart(2, "0")}_task`;
  let name = first;
  for (let n = 2; taken.includes(name); n++) name = `${first}_${n}`;
  return name;
}
function load(): RecordForm {
  const form: RecordForm = { dataset: freshName(), task: "", episodes: 5, episode_s: 20, countdown_s: 3, only_successes: false, review: true, append: false };
  try {
    const saved = JSON.parse(localStorage.getItem(KEY) ?? "{}") ?? {};
    for (const key of Object.keys(form) as (keyof RecordForm)[]) {
      if (typeof saved[key] === typeof form[key]) Object.assign(form, { [key]: saved[key] });
    }
  } catch { /* storage unavailable or broken */ }
  return { ...form, append: false }; // adding to a dataset is chosen each time
}
export const useForm = create<RecordForm>(load);

interface Recording {
  datasets: Dataset[];
  datasetsLoaded: boolean;
  datasetsError: boolean;
  datasetsAt: string;
  goal: Goal | null;
  refused: string; // why the agent did not start; gone when the form changes
  takes: Record<number, Take>; // episodes of the running recording, as far as this tab saw them
  result: { name: string; checked?: boolean } | null; // the recording that just ended; `checked`: the list was read since
}
const nothing: Recording = { datasets: [], datasetsLoaded: false, datasetsError: false, datasetsAt: "", goal: null, refused: "", takes: {}, result: null };
export const useRecording = create<Recording>(() => ({ ...nothing, goal: loadGoal() }));
let datasetsAsk = 0;
let datasetsPending: Promise<boolean> | null = null;

export function setForm(change: Partial<RecordForm>) {
  useForm.setState(change);
  useRecording.setState({ refused: "" });
  try { localStorage.setItem(KEY, JSON.stringify({ ...useForm.getState(), append: false, dataset_id: undefined })); } catch { /* unavailable */ }
}
export function resetRecording() {
  datasetsAsk++;
  datasetsPending = null;
  useForm.setState(load(), true);
  useRecording.setState({ ...nothing, goal: loadGoal() }, true);
}

/** Whether the list could be read. Without it the agent still checks the name when recording starts. */
export async function loadDatasets(): Promise<boolean> {
  const mine = ++datasetsAsk;
  const run: Promise<boolean> = (async (): Promise<boolean> => {
    try {
      const { datasets } = await api<{ datasets?: Dataset[] }>("/api/datasets", { timeout: 15_000 });
      if (mine !== datasetsAsk) return datasetsPending ? await datasetsPending : true;
      useRecording.setState({
        datasets: Array.isArray(datasets) ? datasets : [],
        datasetsLoaded: true,
        datasetsError: false,
        datasetsAt: new Date().toLocaleTimeString("en-GB").slice(0, 5),
      });
      return true;
    } catch {
      if (mine !== datasetsAsk) return datasetsPending ? await datasetsPending : false;
      useRecording.setState({ datasetsError: true });
      return false;
    }
  })();
  datasetsPending = run;
  return run;
}

const own = (row: Dataset) => row.root_kind === "write" && !row.linked && !row.name.includes("/");
/** Datasets that can take episodes of the arm in use. The agent checks cameras and calibration. */
export const appendable = (rows: Dataset[], { sim, mock }: Pick<PanelStatus, "sim" | "mock">) => rows.filter((row) => own(row) && !row.imported && !row.merged
  && ["complete", "repaired"].includes(row.recording_status ?? "") && row.source !== "mixed"
  && (row.source === "sim") === sim && (sim || (row.source === "mock") === mock));

export type FormProblem = "name" | "taken" | "missing" | "task" | "number";
export function formProblems(form: RecordForm, rows: Dataset[]): Partial<Record<"dataset" | "task" | "numbers", FormProblem>> {
  const taken = rows.some(({ name, root_kind }) => name === form.dataset && root_kind === "write");
  const task = form.task.trim();
  return {
    ...(!NAME.test(form.dataset) ? { dataset: form.append ? "missing" : "name" } : !form.append && taken ? { dataset: "taken" } : {}),
    ...(!task || task.length > TASK_LENGTH ? { task: "task" } : {}),
    ...(form.episodes === null || form.episode_s === null || form.countdown_s === null ? { numbers: "number" } : {}),
  };
}

export const addTo = (row: Dataset) => {
  useRecording.setState({ result: null });
  setForm({ append: true, dataset: row.name, dataset_id: row.dataset_id, ...(row.task ? { task: row.task } : {}) });
};
export const startNew = () => {
  useRecording.setState({ result: null });
  setForm({ append: false, dataset_id: undefined, dataset: freshName(useRecording.getState().datasets.map(({ name }) => name)) });
};

/** Room for the temporary frames of one episode this long: the agent has the same rule. */
export function diskNeed(config: Config | null, seconds: number | null): number | null {
  const cameras = Object.values(config?.cameras ?? {});
  const hz = config?.loop?.record_hz;
  if (!cameras.length || !hz || seconds === null) return null;
  const bytes = cameras.reduce((sum, { width, height }) => sum + width * height * 3, 0) * hz * seconds * 1.05;
  return (2 * bytes + 2 ** 30) / 1e9;
}

export async function startRecording(sim: boolean) {
  const { dataset, task, episodes, episode_s, countdown_s, append, dataset_id, only_successes, review } = useForm.getState();
  const there = append ? useRecording.getState().datasets.find((row) => row.dataset_id === dataset_id)?.episodes ?? 0 : 0;
  useRecording.setState({ refused: "", result: null });
  try {
    await send("record_start", { dataset, task: task.trim(), episodes, episode_s, countdown_s, append, review,
      ...(append ? { dataset_id } : {}), ...(sim ? { only_successes } : {}) });
    dismissCommand("record_start");
    setGoal({ dataset, episodes: there + (episodes ?? 0) });
    useForm.setState({ append: false, dataset_id: undefined });
  } catch (error) { useRecording.setState({ refused: (error as Error).message }); }
}

export const RECORDING_STATES = ["RECORDING", "RESETTING", "SAVING"];
export const recordingNow = (status: PanelStatus) => RECORDING_STATES.includes(status.state) && Boolean(status.job.dataset);

/** A command for the phase that is on the screen (`token`, as it was drawn): the agent refuses it
 * when the recording went on meanwhile. */
export const recordCommand = (type: Extract<CommandType, `record_${string}`>, token: string, args: Record<string, unknown> = {}) =>
  command(type, token ? { ...args, expected_phase_token: token } : args);
export function mayGoOn({ job }: PanelStatus): boolean {
  if (job.stop_requested) return false;
  if (job.phase === "recording" && (job.frame ?? 0) < (job.min_frames_to_save ?? 0)) return false; // too short to be kept
  return ["ready", "countdown", "recording", "review"].includes(job.phase ?? "") || (job.phase === "saving" && !job.next_queued);
}

/** Whether an episode has something the person should look at. */
export const troubled = (take: Take) => !take.timing_ok || (take.still_joints ?? []).length > 0;

/** Reads what the recording left, and gives the form a free name for the next one. */
async function finished(name: string) {
  useRecording.setState({ result: { name } });
  if (!(await loadDatasets()) || useRecording.getState().result?.name !== name) return;
  useRecording.setState({ result: { name, checked: true } });
  const { datasets } = useRecording.getState();
  const form = useForm.getState();
  if (!form.append && form.dataset === name && datasets.some((row) => row.name === name)) setForm({ dataset: freshName(datasets.map((row) => row.name)) });
}

/** Keeps the episodes and the result of a recording, whichever page is open. */
export function useWatchRecording() {
  useEffect(() => usePanel.subscribe(({ status }, { status: before }) => {
    if (!status || status === before) return;
    const was = before && recordingNow(before) ? before.job.dataset : null;
    const is = recordingNow(status) ? status.job.dataset : null;
    if (is && is !== was) useRecording.setState({ takes: {}, result: null });
    const last = is ? status.job.last_episode : null;
    if (last) {
      const { takes } = useRecording.getState();
      if (takes[last.index]?.frames !== last.frames || takes[last.index]?.wall_s !== last.wall_s) useRecording.setState({ takes: { ...takes, [last.index]: last } });
    }
    if (was && !is && status.state === "IDLE") void finished(was);
    else if (before?.job.dataset && !status.job.dataset) void loadDatasets();
  }), []);
}
