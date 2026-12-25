import { useEffect, useEffectEvent, useRef, useState, type KeyboardEvent } from "react";
import { NOTHING_COVERED } from "../shell/safeArea";
import { text } from "../text/en";
import { Angles } from "./Angles";
import { loadRenderer } from "./loadRenderer";
import css from "./Stage.module.css";
import type { StageRenderer } from "./three/renderer";
import { useRendererState } from "./useRenderer";

interface Props { joints: string[]; measured: Record<string, number>; command: Record<string, number>; gripperTurn: number; label: string; marked?: string | null }

/** The one 3D canvas with the arm of a recording: where it was, and see-through where it was told
 * to go. Nothing of the arm of now is in it. */
export function RecordedArm({ joints, measured, command, gripperTurn, label, marked = null }: Props) {
  const host = useRef<HTMLDivElement>(null);
  const [renderer, setRenderer] = useState<StageRenderer | null>(null);
  const state = useRendererState();
  // Both arms keep the last value of a joint. Neither page begins with the pose of the other.
  const toMiddle = useEffectEvent((made: StageRenderer) => {
    const middle = Object.fromEntries(joints.map((name) => [name, 0]));
    made.setJoints({ follower: middle, leader: middle });
    made.setJoints({ follower: middle, leader: {} });
  });
  useEffect(() => {
    const element = host.current!;
    let stop: (() => void) | undefined;
    let wanted = true;
    void loadRenderer().then((made) => {
      if (!wanted || !made) return;
      made.setTable(null);
      toMiddle(made);
      made.setLive(true); // the command is drawn only then
      made.setSafeArea(NOTHING_COVERED); // the page before had panels over its view
      made.attach(element);
      setRenderer(made);
      stop = () => { made.setLive(false); made.turnGripper(0); made.markJoint(null); toMiddle(made); made.detach(element); };
    });
    return () => { wanted = false; stop?.(); };
  }, []);
  useEffect(() => { renderer?.turnGripper(gripperTurn); }, [renderer, gripperTurn]);
  useEffect(() => { renderer?.setJoints({ follower: measured, leader: command }); }, [renderer, measured, command]);
  useEffect(() => { renderer?.markJoint(marked); }, [renderer, marked]);
  const press = (event: KeyboardEvent) => { if (!event.metaKey && !event.ctrlKey && !event.altKey && renderer?.key(event.key, event.shiftKey)) event.preventDefault(); };
  return <>
    <div ref={host} className={css.canvas} tabIndex={0} role="img" aria-label={`${label}. ${text.views.keys}`} onKeyDown={press} />
    {state === "ready" ? <div className={css.tools} style={{ top: 8, left: 8 }}><Angles /></div> : <p className={css.empty}>{state === "none" ? text.views.no3d : text.views.loading}</p>}
  </>;
}
