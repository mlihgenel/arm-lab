import { useEffect, useRef, useState } from "react";
import { live } from "../api/live";
import { connected } from "../state/arm";
import { useStatus } from "../state/panel";
import { useScene3d } from "../state/scene3d";
import { loadRenderer } from "./loadRenderer";
import type { StageRenderer } from "./three/renderer";

/** The 3D view of the page, with the arm and the objects where they are now. Where the leader is stands
 * in the table of the joints: a second arm, drawn into the first, was hard to read. `bare`: without the table of a scene. Null until it is there. */
export function useLiveRenderer(bare = false): StageRenderer | null {
  const [renderer, setRenderer] = useState<StageRenderer | null>(null);
  const isLive = useStatus((status) => connected(status.state), false);
  const scene = useScene3d();
  const liveChange = useStatus((status) => Boolean(status.sim_scene_trying || status.sim_scene_undo || status.switch?.temporary), false);
  const keepTable = useStatus((status) => Boolean(status.sim && (status.sim_scene_trying || status.sim_scene_undo || status.switch?.temporary || status.switch?.scene)), false);
  const table = bare ? null : scene;
  const hadTable = useRef(false);
  const turn = useStatus((status) => (status.sim ? status.sim_gripper_turn : 0), 0) ?? 0;
  useEffect(() => {
    let wanted = true;
    void loadRenderer().then((made) => { if (wanted) setRenderer(made); });
    return () => { wanted = false; };
  }, []);
  useEffect(() => {
    if (!renderer) return;
    renderer.setJoints({ follower: {}, leader: {} }); // it was away, and the arm may be another one
    return live.joints((joints) => renderer.setJoints({ ...joints, leader: {} }));
  }, [renderer]);
  useEffect(() => { renderer?.setLive(isLive); }, [renderer, isLive]);
  useEffect(() => {
    if (!renderer) return;
    if (keepTable && !table && !bare && hadTable.current) return;
    if (liveChange && table) renderer.setTable(table, true); else renderer.setTable(table);
    hadTable.current = table !== null;
  }, [renderer, table, liveChange, keepTable, bare]);
  useEffect(() => { renderer?.turnGripper(turn); }, [renderer, turn]);
  return renderer;
}
