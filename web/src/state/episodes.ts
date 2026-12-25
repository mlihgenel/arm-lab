import { useEffect, useState } from "react";
import { episodeClip, episodeDetail, episodeFrames, episodePage, type EpisodeDetail, type EpisodeRow } from "../api/episodes";

/** One page of a dataset's episodes, which starts at `offset` of `total`. `ready`: it is the answer for what is asked now. */
export interface EpisodeList { rows: EpisodeRow[]; offset: number; total: number; fps: number; cameras: string[]; known: boolean; ready: boolean; failed: string }
const empty: EpisodeList = { rows: [], offset: 0, total: 0, fps: 30, cameras: [], known: true, ready: false, failed: "" };

/** The episodes around the one that is asked for: `asked` counts from 1, as in the address. */
export function useEpisodes(dataset: string, asked: string): EpisodeList & { again: () => void } {
  const [list, setList] = useState({ of: "", key: "", ...empty });
  const [tries, setTries] = useState(0);
  const number = /^\d+$/.test(asked) && Number.isSafeInteger(Number(asked)) ? Number(asked) : 1;
  const around = Math.max(0, number - 1);
  const mine = list.of === dataset;
  const key = mine && list.rows.some(({ index }) => index === around) ? list.key : `${dataset} ${around}`;
  const here = mine && key === list.key;
  useEffect(() => {
    if (here) return;
    let wanted = true;
    episodePage(dataset, around).then((page) => {
      if (wanted) setList({ of: dataset, key, rows: page.episodes, offset: page.offset, total: page.total, fps: page.fps, cameras: page.cameras, known: page.quality_known, ready: true, failed: "" });
    }, (error: Error) => { if (wanted) setList({ of: dataset, key, ...empty, failed: error.message }); });
    return () => { wanted = false; };
  }, [dataset, around, key, here, tries]);
  const again = () => { setList({ of: "", key: "", ...empty }); setTries((count) => count + 1); };
  return { ...(mine ? list : empty), ready: here && list.ready, again };
}

/** The joint values of an episode: what the charts draw, and every single frame. */
export interface Joints { detail: EpisodeDetail; frames: Float32Array }
export function useJoints(dataset: string, index: number): { joints: Joints | null; failed: string } {
  const [read, setRead] = useState<{ key: string; joints: Joints | null; failed: string } | null>(null);
  const key = `${dataset} ${index}`;
  useEffect(() => {
    const gone = new AbortController();
    const keep = (joints: Joints | null, failed = "") => { if (!gone.signal.aborted) setRead({ key: `${dataset} ${index}`, joints, failed }); };
    Promise.all([episodeDetail(dataset, index), episodeFrames(dataset, index, gone.signal)])
      .then(([detail, frames]) => keep({ detail, frames }), (error: Error) => keep(null, error.message));
    return () => gone.abort();
  }, [dataset, index]);
  return read?.key === key ? read : { joints: null, failed: "" };
}

/** The values of one frame by joint, without the ones that are missing. */
export function valuesAt({ detail: { joints }, frames }: Joints, frame: number): { command: Record<string, number>; measured: Record<string, number> } {
  const width = 1 + 2 * joints.length;
  const row = frames.subarray(frame * width, (frame + 1) * width);
  const pick = (from: number) => Object.fromEntries(joints.flatMap((name, i) => {
    const value = row[from + i];
    return value === undefined || Number.isNaN(value) ? [] : [[jointName(name), value]];
  }));
  return { command: pick(1), measured: pick(1 + joints.length) };
}
/** LeRobot calls a joint's position "shoulder_pan.pos". */
export const jointName = (name: string) => name.replace(/\.pos$/, "");

/** The video of one camera: null while it is made. Its address is released with the component. */
export function useClip(dataset: string, index: number, camera: string) {
  const [clip, setClip] = useState<{ url: string } | { failed: string } | null>(null);
  const [tries, setTries] = useState(0);
  useEffect(() => {
    const gone = new AbortController();
    let url = "";
    episodeClip(dataset, index, camera, gone.signal).then((made) => {
      if (gone.signal.aborted) return;
      url = URL.createObjectURL(made);
      setClip({ url });
    }, (error: Error) => { if (!gone.signal.aborted) setClip({ failed: error.message }); });
    return () => { gone.abort(); if (url) URL.revokeObjectURL(url); };
  }, [dataset, index, camera, tries]);
  return { clip, fail: (failed: string) => setClip({ failed }), again: () => { setClip(null); setTries((count) => count + 1); } };
}
