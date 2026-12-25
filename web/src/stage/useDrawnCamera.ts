import { useStatus } from "../state/panel";
import { usePrefs } from "../state/prefs";
import { useScene3d, type SceneCamera } from "../state/scene3d";
import { useRendererState } from "./useRenderer";

/** What the panel needs to draw the picture of a simulated camera itself. Null: a real camera, or
 * something is not known. */
function useCameraOfScene(name: string): { seen: SceneCamera; size: [number, number] } | null {
  const source = useStatus((status) => status.cameras[name]?.source, null);
  const width = useStatus((status) => (status.cameras[name]?.size?.[0] ?? 0) as number, 0);
  const height = useStatus((status) => (status.cameras[name]?.size?.[1] ?? 0) as number, 0);
  const scene = useScene3d();
  const ready = useRendererState() === "ready";
  const seen = source ? scene?.cameras?.[source] : undefined;
  return ready && seen && width && height ? { seen, size: [width, height] } : null;
}

/** Null too when the person wants to see what is recorded. */
export function useDrawnCamera(name: string) {
  const recorded = usePrefs((prefs) => prefs.recorded);
  const known = useCameraOfScene(name);
  return recorded ? null : known;
}
export const useCanDraw = (name: string) => useCameraOfScene(name) !== null;
