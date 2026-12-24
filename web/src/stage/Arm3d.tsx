import { useEffect, useRef, useState, type KeyboardEvent } from "react";
import { live } from "../api/live";
import { NOTHING_COVERED, useSafeArea } from "../shell/safeArea";
import { connected } from "../state/arm";
import { useStatus } from "../state/panel";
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
  const leader = useStatus((status) => connected(status.state), false);

  useEffect(() => {
    const element = host.current!;
    let stop: (() => void) | undefined;
    let wanted = true;
    void loadRenderer().then((made) => {
      if (!wanted || !made) return;
      made.attach(element);
      const off = live.joints((joints) => made.setJoints(joints));
      stop = () => { off(); made.detach(element); };
      setRenderer(made);
    });
    return () => { wanted = false; stop?.(); };
  }, []);
  useEffect(() => { renderer?.showLeader(leader); }, [renderer, leader]);
  useEffect(() => { renderer?.setSafeArea(large ? area : NOTHING_COVERED); }, [renderer, large, area]);

  const press = (event: KeyboardEvent) => { if (large && renderer?.key(event.key)) event.preventDefault(); };
  return <>
    <div ref={host} className={css.canvas} tabIndex={large ? 0 : -1} role="img" aria-label={text.views.keys} onKeyDown={press} />
    {state !== "ready" && <p className={css.empty}>{state === "none" ? text.views.no3d : text.views.loading}</p>}
  </>;
}
