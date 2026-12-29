import { useEffect, useRef, useState } from "react";
import { live } from "../api/live";
import { connected, switching } from "../state/arm";
import { useStatus } from "../state/panel";
import { useScene3dLoad } from "../state/scene3d";
import { loadRenderer } from "./loadRenderer";
import type { StageRenderer } from "./three/renderer";

/** The 3D view of the page, with the arm and the objects where they are now. Where the leader is stands
 * in the table of the joints: a second arm, drawn into the first, was hard to read. `bare`: without the table of a scene. Null until it is there. */
export function useLiveRenderer(bare = false): StageRenderer | null {
  const [renderer, setRenderer] = useState<StageRenderer | null>(null);
  const isLive = useStatus((status) => connected(status.state), false);
  const sim = useStatus((status) => status.sim, false);
  const inSwitch = useStatus((status) => status.sim && switching(status), false);
  const switchId = useStatus((status) => status.switch?.id ?? null, null);
  const switchStep = useStatus((status) => status.switch?.step ?? null, null);
  const liveChange = useStatus((status) => Boolean(status.sim_scene_trying || status.sim_scene_undo || status.switch?.temporary), false);
  const { scene, failed: sceneFailed } = useScene3dLoad();
  const table = bare ? null : scene;
  const hadTable = useRef(false);
  const holding = useRef(false);
  const seenSwitch = useRef<string | null>(null);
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
    if (!sim || bare || switchStep === "failed") {
      holding.current = false;
    } else if (inSwitch) {
      holding.current = true;
      if (switchId) seenSwitch.current = switchId;
    } else if (switchId && switchId !== seenSwitch.current && switchStep === "done") {
      seenSwitch.current = switchId;
      holding.current = !sceneFailed;
    } else if (sceneFailed) {
      holding.current = false;
    }
    if (holding.current && !table && hadTable.current && (inSwitch || !sceneFailed)) return;
    if (liveChange && table) renderer.setTable(table, true); else renderer.setTable(table);
    hadTable.current = table !== null;
    if (table !== null) holding.current = false;
  }, [renderer, table, liveChange, sim, bare, inSwitch, switchId, switchStep, sceneFailed]);
  useEffect(() => { renderer?.turnGripper(turn); }, [renderer, turn]);
  return renderer;
}
