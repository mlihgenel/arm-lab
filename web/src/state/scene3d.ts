import { useEffect, useState } from "react";
import { api } from "../api/http";
import { useStatus } from "./panel";

type Three = [number, number, number];
type Turn = [w: number, x: number, y: number, z: number];
interface Shape { pos: Three; quat: Turn; color: string }
/** Whole lengths in metres; z is up. */
export type Geom = Shape & ({ shape: "box"; size: Three } | { shape: "mesh"; vertices: number[]; faces: number[] });
/** `GET /api/scene3d/{name}`: what stays where it is, and what can move. */
export interface Scene3d {
  scene: string;
  statics: { id: string; pos: Three; quat: Turn; geoms: Geom[] }[];
  bodies: { id: string; geoms: Geom[] }[];
}

const RETRY_MS = 3000;
const known = new Map<string, Scene3d>();
const asked = new Map<string, Promise<Scene3d>>();

/** Asked for once; again after a failure. */
function loadScene(name: string): Promise<Scene3d> {
  const waiting = asked.get(name);
  if (waiting) return waiting;
  const answer = api<Scene3d>(`/api/scene3d/${encodeURIComponent(name)}`).then(
    (scene) => { known.set(name, scene); return scene; },
    (error) => { asked.delete(name); throw error; });
  asked.set(name, answer);
  return answer;
}

/** The scene on the simulated table; null for a real arm and until it is known. */
export function useScene3d(): Scene3d | null {
  const name = useStatus((status) => (status.sim ? status.sim_scene : null), null);
  const [found, setFound] = useState<Scene3d | null>(null);
  useEffect(() => {
    if (!name || known.has(name)) return;
    let wanted = true;
    let timer: ReturnType<typeof setTimeout>;
    const load = () => loadScene(name).then(
      (scene) => { if (wanted) setFound(scene); },
      () => { if (wanted) timer = setTimeout(load, RETRY_MS); });
    void load();
    return () => { wanted = false; clearTimeout(timer); };
  }, [name]);
  return name ? known.get(name) ?? (found?.scene === name ? found : null) : null;
}
export const forgetScenes = () => { known.clear(); asked.clear(); };
