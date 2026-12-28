import { useEffect, useState } from "react";
import { api } from "../api/http";
import { isJobActive, useJobs } from "./jobs";
import { usePanel, useStatus } from "./panel";
import { setPrefs, usePrefs } from "./prefs";
import { isOtherScene, type Round, type RoundRow } from "./rounds";

/** Where the object lay when a try began, in metres on the table. */
export interface TryMark { at: [number, number]; worked: boolean }
export interface LastTest { id: string; scene: NonNullable<Round["scene"]>; until: number; marks: TryMark[] }
const NEW_MS = 24 * 3_600_000; // an older one says nothing about what is done now

async function read(): Promise<LastTest | null> {
  const { rounds } = await api<{ rounds: RoundRow[] }>("/api/evaluations", { timeout: 15_000 });
  const ended = ({ closed_at }: RoundRow) => (closed_at ? new Date(closed_at).getTime() : 0);
  const last = rounds.filter(({ by, target }) => by === "exam" && target === "sim").sort((a, b) => ended(b) - ended(a))[0];
  if (!last || last.models !== 1 || Date.now() - ended(last) > NEW_MS) return null;
  const { round } = await api<{ round: Round }>(`/api/evaluations/${encodeURIComponent(last.id)}`, { timeout: 15_000 });
  const marks = round.tries.flatMap(({ start_at, worked }) => (start_at && worked !== null ? [{ at: start_at, worked }] : []));
  return round.scene && { id: round.id, scene: round.scene, until: ended(last) + NEW_MS, marks };
}

/** The newest test in simulation, when it was in the scene that is on the table and was not cleared. */
export function useLastTest(): LastTest | null {
  const open = usePanel(({ link }) => link === "open");
  const scene = useStatus((status) => (status.sim ? status.sim_scene : null), null);
  const id = useStatus((status) => status.sim_scene_id, null), turn = useStatus((status) => status.sim_gripper_turn, null);
  const active = useJobs(({ jobs }) => jobs.filter(isJobActive).map((job) => job.id).join()); // one can end as another begins
  const off = usePrefs((prefs) => prefs.marksOff);
  const [found, setFound] = useState<LastTest | null>(null);
  useEffect(() => {
    if (!open || !scene) return;
    let on = true;
    read().then((test) => { if (on) setFound(test); }, () => { /* the marks are only a help */ });
    return () => { on = false; };
  }, [open, scene, active]);
  useEffect(() => {
    if (!found) return;
    const timer = setTimeout(() => setFound(null), Math.max(0, found.until - Date.now()));
    return () => clearTimeout(timer);
  }, [found]);
  return found && scene && !isOtherScene(found.scene, { sim_scene: scene, sim_scene_id: id, sim_gripper_turn: turn }) && found.id !== off && found.marks.length ? found : null;
}
export const clearMarks = (id: string) => setPrefs({ marksOff: id });
