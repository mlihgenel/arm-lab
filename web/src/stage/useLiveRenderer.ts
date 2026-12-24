import { useEffect, useState } from "react";
import { live } from "../api/live";
import { connected } from "../state/arm";
import { useStatus } from "../state/panel";
import { useScene3d } from "../state/scene3d";
import { loadRenderer } from "./loadRenderer";
import type { StageRenderer } from "./three/renderer";

/** The 3D view of the page, with the arm and the objects where they are now. Null until it is there. */
export function useLiveRenderer(): StageRenderer | null {
  const [renderer, setRenderer] = useState<StageRenderer | null>(null);
  const isLive = useStatus((status) => connected(status.state), false);
  const table = useScene3d();
  const turn = useStatus((status) => (status.sim ? status.sim_gripper_turn : 0), 0) ?? 0;
  useEffect(() => {
    let wanted = true;
    void loadRenderer().then((made) => { if (wanted) setRenderer(made); });
    return () => { wanted = false; };
  }, []);
  useEffect(() => (renderer ? live.joints((joints) => renderer.setJoints(joints)) : undefined), [renderer]);
  useEffect(() => { renderer?.setLive(isLive); }, [renderer, isLive]);
  useEffect(() => { renderer?.setTable(table); }, [renderer, table]);
  useEffect(() => { renderer?.turnGripper(turn); }, [renderer, turn]);
  return renderer;
}
