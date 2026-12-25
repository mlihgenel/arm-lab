import { useCallback, useEffect, useRef } from "react";
import { live } from "../../api/live";
import type { RobotJoint } from "../../api/types.gen";
import { refusal } from "../../state/arm";
import { grab, moveJoint, release, useByHand } from "../../state/byHand";
import { usePanel } from "../../state/panel";
import css from "./Operate.module.css";

const MOVES = /^(Arrow|Page|Home$|End$)/;

/** Moves one joint of the simulated arm. It stays where it was put; before that, and after a stop,
 *  it shows where the arm is. */
export function JointSlider({ joint: { name, title, unit }, low, high }: { joint: RobotJoint; low: number; high: number }) {
  const input = useRef<HTMLInputElement>(null);
  const arm = useRef<number | undefined>(undefined);
  const goal = useByHand(({ goals }) => goals[name]);
  const why = usePanel((panel) => refusal("sim_joints", panel));
  const draw = useCallback(() => {
    const value = useByHand.getState().goals[name] ?? arm.current;
    if (value === undefined || !input.current) return;
    input.current.value = String(value);
    input.current.setAttribute("aria-valuetext", `${Math.round(value)}${unit === "percent" ? " %" : "°"}`);
  }, [name, unit]);
  useEffect(() => live.joints(({ follower }) => { arm.current = follower[name]; draw(); }), [name, draw]);
  useEffect(draw, [goal, draw]);
  useEffect(() => () => release(name), [name]); // gone under the finger: nobody tells that it was lifted
  const keys = useRef(new Set<string>());
  const end = (by: string) => { release(name, by); draw(); };
  // A finger stays on it when a second one takes the focus to press Stop; the keys do not.
  const endKeys = () => { keys.current.forEach(end); keys.current.clear(); };
  return (
    <input ref={input} type="range" aria-label={title} className={css.slider} min={low} max={high} step="any" defaultValue={0}
      disabled={why !== null} title={why ?? undefined}
      onPointerDown={({ pointerId, isPrimary }) => grab(name, `p${pointerId}`, isPrimary)}
      onPointerUp={({ pointerId }) => end(`p${pointerId}`)} onPointerCancel={({ pointerId }) => end(`p${pointerId}`)} onBlur={endKeys}
      onKeyDown={({ code, repeat }) => { if (!repeat && MOVES.test(code)) { keys.current.add(code); grab(name, code); } }}
      onKeyUp={({ code }) => { if (keys.current.delete(code)) end(code); }}
      onChange={({ target }) => moveJoint(name, Number(target.value))} />
  );
}
