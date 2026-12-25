import { useEffect, useState } from "react";
import { episodeClip, episodeDetail, episodeFrames, episodePage, type EpisodeDetail, type EpisodePage, type EpisodeRow } from "../api/episodes";

export interface EpisodeList { rows: EpisodeRow[]; total: number; fps: number; cameras: string[]; known: boolean; failed: string }
const empty: EpisodeList = { rows: [], total: -1, fps: 30, cameras: [], known: true, failed: "" };

/** All episodes of a dataset, page after page. `total` is -1 until the first page is there. */
export function useEpisodes(dataset: string): EpisodeList & { again: () => void } {
  const [list, setList] = useState({ of: dataset, ...empty });
  const [tries, setTries] = useState(0);
  useEffect(() => {
    let wanted = true;
    const read = async () => {
      const rows: EpisodeRow[] = [];
      let page: EpisodePage;
      do {
        page = await episodePage(dataset, rows.length);
        if (!wanted) return;
        rows.push(...page.episodes);
        setList({ of: dataset, rows: [...rows], total: page.total, fps: page.fps, cameras: page.cameras, known: page.quality_known, failed: "" });
      } while (page.episodes.length && rows.length < page.total);
    };
    read().catch((error: Error) => { if (wanted) setList({ of: dataset, ...empty, failed: error.message }); });
    return () => { wanted = false; };
  }, [dataset, tries]);
  return { ...(list.of === dataset ? list : empty), again: () => setTries((count) => count + 1) };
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
