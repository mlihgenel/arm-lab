import { useEffect } from "react";
import { create } from "zustand";
import { api } from "../api/http";
import { text } from "../text/en";
import { usePanel, useStatus } from "./panel";

/** A row of `GET /api/scenes`. */
export interface SceneRow { name: string; title: string; task: string; builtin: boolean; revision: string | null; problem: string | null }

const useStore = create<{ rows: SceneRow[] }>(() => ({ rows: [] }));
export const resetScenes = () => useStore.setState({ rows: [] });

const load = () => api<{ scenes?: SceneRow[] }>("/api/scenes").then(
  ({ scenes }) => { if (Array.isArray(scenes)) useStore.setState({ rows: scenes }); },
  () => {}); // the built-in scenes are known without it

/** The simulated scenes. A person can put a file there at any time, so the list is read again when a
 *  scene can be chosen and when the person comes back to this window. */
export function useScenes(): SceneRow[] {
  const sim = useStatus((status) => status.sim, false);
  const choosing = useStatus((status) => status.state === "DISCONNECTED", false);
  const open = usePanel((panel) => panel.link === "open");
  useEffect(() => {
    if (!sim || !open) return;
    const again = () => void load();
    again();
    addEventListener("focus", again);
    return () => removeEventListener("focus", again);
  }, [sim, open, choosing]);
  return useStore((store) => store.rows);
}
/** What a person calls the scene. */
export const sceneTitle = (name: string, rows = useStore.getState().rows) =>
  text.sim.scenes[name] ?? (rows.find((row) => row.name === name)?.title || name);
