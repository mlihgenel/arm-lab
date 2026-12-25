import { useEffect, useEffectEvent, useRef, useState, type KeyboardEvent } from "react";
import { text } from "../text/en";
import { Angles } from "./Angles";
import { loadRenderer } from "./loadRenderer";
import css from "./Stage.module.css";
import type { StageRenderer } from "./three/renderer";
import { useRendererState } from "./useRenderer";

interface Props { measured: Record<string, number>; command: Record<string, number>; gripperTurn: number; label: string }

/** The one 3D canvas with the arm of a recording: where it was, and see-through where it was told
 * to go. Nothing of the arm of now is in it. */
export function RecordedArm({ measured, command, gripperTurn, label }: Props) {
  const host = useRef<HTMLDivElement>(null);
  const [renderer, setRenderer] = useState<StageRenderer | null>(null);
  const state = useRendererState();
  // The other pages do not begin with the last pose of a recording.
  const middle = useEffectEvent(() => Object.fromEntries(Object.keys(measured).map((name) => [name, 0])));
  useEffect(() => {
    const element = host.current!;
    let stop: (() => void) | undefined;
    let wanted = true;
    void loadRenderer().then((made) => {
      if (!wanted || !made) return;
      made.setTable(null);
      made.setLive(true); // the command is drawn only then
      made.attach(element);
      setRenderer(made);
      stop = () => { made.setLive(false); made.turnGripper(0); made.setJoints({ follower: middle(), leader: {} }); made.detach(element); };
    });
    return () => { wanted = false; stop?.(); };
  }, []);
  useEffect(() => { renderer?.turnGripper(gripperTurn); }, [renderer, gripperTurn]);
  useEffect(() => { renderer?.setJoints({ follower: measured, leader: command }); }, [renderer, measured, command]);
  const press = (event: KeyboardEvent) => { if (!event.metaKey && !event.ctrlKey && !event.altKey && renderer?.key(event.key, event.shiftKey)) event.preventDefault(); };
  return <>
    <div ref={host} className={css.canvas} tabIndex={0} role="img" aria-label={`${label}. ${text.views.keys}`} onKeyDown={press} />
    {state === "ready" ? <div className={css.tools} style={{ top: 8, left: 8 }}><Angles /></div> : <p className={css.empty}>{state === "none" ? text.views.no3d : text.views.loading}</p>}
  </>;
}
