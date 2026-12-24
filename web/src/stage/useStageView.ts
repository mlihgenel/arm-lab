import { useMemo } from "react";
import type { Page } from "../routes";
import { useStatus } from "../state/panel";
import { setPrefs, usePrefs } from "../state/prefs";
import { useRendererState } from "./useRenderer";

export type ViewId = "3d" | `cam:${string}`;
export const cameraOf = (view: ViewId) => (view === "3d" ? null : view.slice(4));

/** Which views there are and which one is large. Kept in this browser for each page, separately
 * for the simulation and the real arm. */
export function useStageView(page: Page) {
  const sim = useStatus((status) => status.sim, false);
  // One text, so that a status with the same cameras draws nothing again.
  const cameras = useStatus((status) => JSON.stringify(Object.entries(status.cameras)
    .sort(([, a], [, b]) => Number(b.primary) - Number(a.primary)).map(([name]) => name)), "[]");
  const views = useMemo<ViewId[]>(() => ["3d", ...(JSON.parse(cameras) as string[]).map((name) => `cam:${name}` as const)], [cameras]);
  const no3d = useRendererState() === "none";
  const key = `${page}.${sim ? "sim" : "real"}`;
  const saved = usePrefs((prefs) => prefs.views[key]);

  // The 3D view does not know the objects of the simulated table yet: there the camera is needed.
  const first = (page === "operate" && !sim ? "3d" : views[1]) ?? "3d";
  const chosen = views.find((view) => view === saved?.main) ?? first;
  const main = chosen === "3d" && no3d ? views[1] ?? "3d" : chosen;
  const keep = (change: { main?: ViewId; grid?: boolean }) =>
    setPrefs({ views: { ...usePrefs.getState().views, [key]: { ...saved, ...change } } });
  return {
    views, main, grid: Boolean(saved?.grid) && views.length > 1,
    show: (view: ViewId) => keep({ main: view, grid: false }),
    setGrid: (grid: boolean) => keep({ grid }),
  };
}
