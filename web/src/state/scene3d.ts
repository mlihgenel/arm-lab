import { useEffect, useState } from "react";
import { api, ApiError } from "../api/http";
import { useStatus } from "./panel";

type Three = [number, number, number];
type Turn = [w: number, x: number, y: number, z: number];
/** `surface`: a picture in /static/assets/table, a metre wide, with this colour on the whole. */
interface Shape { pos: Three; quat: Turn; color: string; surface?: string }
/** Whole lengths in metres; z is up. */
export type Geom = Shape & ({ shape: "box"; size: Three } | { shape: "cylinder"; width: number; height: number } | { shape: "sphere"; width: number }
  | { shape: "mesh"; vertices: number[]; faces: number[] });
/** What a camera of the simulation sees. `on` the gripper it is in the frame of that link; `right` and `up` are those of its picture. */
export interface SceneCamera { on: "gripper" | null; pos: Three; right: Three; up: Three; fovy: number; aspect: number | null }
/** Where light comes from and what it shines on. `width` is the angle of a lamp; without it, as in a ready light, it comes from one direction. Colours are parts of 1. */
export interface LightSource { pos: Three; to: Three; color: Three; shadow: boolean; width: number | null }
export interface SceneLight { sources: LightSource[]; ambient: Three; background: [above: string, below: string] }
/** `GET /api/scene3d/{name}`: what stays where it is, and what can move. */
export interface Scene3d {
  scene: string;
  statics: { id: string; pos: Three; quat: Turn; geoms: Geom[] }[];
  bodies: { id: string; geoms: Geom[] }[];
  light?: SceneLight; // none: the panel shows it in its own
  cameras?: Record<string, SceneCamera>; // by the source of the camera in the status
}

const RETRY_MS = 3000;
const MAX_KNOWN = 8;
const MAX_409_RETRIES = 3;
const known = new Map<string, Scene3d>();
const asked = new Map<string, Promise<Scene3d>>();
const activeKeys = new Map<string, number>();
const conflicts = new Map<string, number>();
const failed = new Set<string>();

function remember(key: string, scene: Scene3d) {
  known.delete(key);
  known.set(key, scene);
  conflicts.delete(key);
  failed.delete(key);
  if (known.size <= MAX_KNOWN) return;
  for (const old of known.keys()) {
    if (known.size <= MAX_KNOWN) break;
    if (old === key || (activeKeys.get(old) ?? 0) > 0) continue;
    known.delete(old);
  }
}

/** Asked for once; again after a failure. The agent answers with the version that is simulated. */
function loadScene(name: string, key: string, revision: string | null): Promise<Scene3d> {
  const waiting = asked.get(key);
  if (waiting) return waiting;
  const answer = api<Scene3d>(`/api/scene3d/${encodeURIComponent(name)}${revision ? `?revision=${encodeURIComponent(revision)}` : ""}`).then(
    (scene) => { asked.delete(key); remember(key, scene); return scene; },
    (error) => {
      asked.delete(key);
      if ((activeKeys.get(key) ?? 0) > 0 && error instanceof ApiError) {
        if (error.status === 404 || error.status === 422) failed.add(key);
        else if (error.status === 409) {
          const count = (conflicts.get(key) ?? 0) + 1;
          conflicts.set(key, count);
          if (count >= MAX_409_RETRIES) failed.add(key);
        }
      }
      throw error;
    });
  asked.set(key, answer);
  return answer;
}

/** The scene on the simulated table and whether loading it terminally failed (404/422 or exhausted 409). */
export function useScene3dLoad(): { scene: Scene3d | null; failed: boolean } {
  const name = useStatus((status) => (status.sim ? status.sim_scene : null), null);
  const revision = useStatus((status) => status.sim_scene_revision, null);
  const key = `${name}@${revision ?? ""}`;
  const [, bump] = useState(0); // drawn again when the scene arrives or terminally fails
  useEffect(() => {
    if (!name) return;
    activeKeys.set(key, (activeKeys.get(key) ?? 0) + 1);
    const cached = known.get(key);
    if (cached) remember(key, cached);
    let wanted = true;
    let timer: ReturnType<typeof setTimeout>;
    const load = () => {
      if ((conflicts.get(key) ?? 0) >= MAX_409_RETRIES) {
        failed.add(key);
        if (wanted) bump((n) => n + 1);
        return;
      }
      void loadScene(name, key, revision).then(
        () => { if (wanted) bump((n) => n + 1); },
        (error) => {
          if (!wanted) return;
          const code = error instanceof ApiError ? error.status : 0;
          if (code === 404 || code === 422 || (code === 409 && (conflicts.get(key) ?? 0) >= MAX_409_RETRIES)) {
            bump((n) => n + 1);
            return;
          }
          timer = setTimeout(load, RETRY_MS);
        });
    };
    if (!cached) void load();
    return () => {
      wanted = false;
      clearTimeout(timer);
      const next = (activeKeys.get(key) ?? 1) - 1;
      if (next <= 0) { activeKeys.delete(key); conflicts.delete(key); failed.delete(key); } else activeKeys.set(key, next);
    };
  }, [name, key, revision]);
  return name ? { scene: known.get(key) ?? null, failed: failed.has(key) } : { scene: null, failed: false };
}
/** The scene on the simulated table; null for a real arm and until it is known. */
export const useScene3d = (): Scene3d | null => useScene3dLoad().scene;
export const forgetScenes = () => { known.clear(); asked.clear(); activeKeys.clear(); conflicts.clear(); failed.clear(); };
