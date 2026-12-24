import { useEffect, useRef, useState, type KeyboardEvent } from "react";
import { live } from "../api/live";
import { NOTHING_COVERED, useSafeArea } from "../shell/safeArea";
import { connected } from "../state/arm";
import { useStatus } from "../state/panel";
import { useScene3d } from "../state/scene3d";
import { text } from "../text/en";
import { loadRenderer } from "./loadRenderer";
import type { StageRenderer } from "./three/renderer";
import { useRendererState } from "./useRenderer";
import css from "./Stage.module.css";

/** The place where the one 3D canvas is shown. `large`: it can be turned and zoomed. */
export function Arm3d({ large }: { large: boolean }) {
  const host = useRef<HTMLDivElement>(null);
  const [renderer, setRenderer] = useState<StageRenderer | null>(null);
  const state = useRendererState();
  const area = useSafeArea();
  const isLive = useStatus((status) => connected(status.state), false);
  const table = useScene3d();
  const turn = useStatus((status) => (status.sim ? status.sim_gripper_turn : 0), 0) ?? 0;

  useEffect(() => {
    const element = host.current!;
    let stop: (() => void) | undefined;
    let wanted = true;
    void loadRenderer().then((made) => {
      if (!wanted || !made) return;
      made.attach(element);
      setRenderer(made);
      const off = live.joints((joints) => made.setJoints(joints));
      stop = () => { off(); made.detach(element); };
    });
    return () => { wanted = false; stop?.(); };
  }, []);
  useEffect(() => { renderer?.setLive(isLive); }, [renderer, isLive]);
  useEffect(() => { renderer?.setTable(table); }, [renderer, table]);
  useEffect(() => { renderer?.turnGripper(turn); }, [renderer, turn]);
  useEffect(() => { renderer?.setSafeArea(large ? area : NOTHING_COVERED); }, [renderer, large, area]);

  const press = (event: KeyboardEvent) => { if (large && renderer?.key(event.key, event.shiftKey)) event.preventDefault(); };
  return <>
    <div ref={host} className={css.canvas} tabIndex={large ? 0 : -1} role="img" aria-label={text.views.keys} onKeyDown={press} />
    {state !== "ready" && <p className={css.empty}>{state === "none" ? text.views.no3d : text.views.loading}</p>}
  </>;
}
