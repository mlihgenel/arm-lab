import { api, ApiError, tabToken } from "./http";
import { text } from "../text/en";

export type EpisodeProblem = "timing" | "arm_still" | "gripper_still" | "missing_file";
/** `index` counts from 0. `success`: whether a simulated task ended well; null when not known. */
export interface EpisodeRow { index: number; length: number; duration_s: number; task: string; problems: EpisodeProblem[]; success: boolean | null }
export interface EpisodePage { total: number; offset: number; fps: number; cameras: string[]; quality_known: boolean; episodes: EpisodeRow[] }
type Values = (number | null)[];
/** At most 600 moments `t`, each with a row of commands (`action`) and of measured positions (`state`). */
export interface EpisodeDetail extends EpisodeRow {
  fps: number; cameras: string[]; joints: string[]; source: string | null; gripper_turn: number; t: number[]; action: Values[]; state: Values[];
}

export const EPISODE_PAGE = 200; // PAGE in armlab/episodes.py
const ASK_MS = 500; // the agent forgets a clip after 5 s without a question
const READ_MS = 15_000;
const of = (dataset: string, more: Record<string, string> = {}) => new URLSearchParams({ dataset_id: dataset, ...more }).toString();

async function binary(path: string, gone: AbortSignal, timeout: number): Promise<Response> {
  let response: Response;
  try {
    response = await fetch(path, { headers: { "X-Armlab-Tab": tabToken() }, signal: AbortSignal.any([gone, AbortSignal.timeout(timeout)]) });
  } catch { throw new ApiError(text.errors.net, 0, "net"); }
  if (response.ok) return response;
  const { error } = await response.json().catch(() => ({})) as { error?: unknown };
  throw new ApiError(typeof error === "string" && error ? error : `HTTP ${response.status}`, response.status);
}

/** The page of the list that has the episode `around`, or the first one when it is not there. */
export const episodePage = (dataset: string, around: number) =>
  api<EpisodePage>(`/api/episodes?${of(dataset, { around: String(around) })}`, { timeout: READ_MS });
export const episodeDetail = (dataset: string, index: number) =>
  api<EpisodeDetail>(`/api/episodes/${index}?${of(dataset)}`, { timeout: READ_MS });
/** Every frame: its time, the command of each joint, the measured position of each joint. */
export const episodeFrames = async (dataset: string, index: number, gone: AbortSignal) =>
  new Float32Array(await (await binary(`/api/episodes/${index}/frames?${of(dataset)}`, gone, READ_MS)).arrayBuffer());
/** The episode alone. The agent makes it the first time, which takes a few seconds: this asks until
 * it is there. No request waits for it, so none keeps the emergency stop from a connection. */
export async function episodeClip(dataset: string, index: number, camera: string, gone: AbortSignal): Promise<Blob> {
  for (;;) {
    const answer = await binary(`/api/episodes/${index}/clip?${of(dataset, { camera })}`, gone, READ_MS);
    if (answer.status !== 202) return answer.blob();
    await new Promise((done) => setTimeout(done, ASK_MS));
    if (gone.aborted) throw new ApiError(text.errors.net, 0, "net");
  }
}
