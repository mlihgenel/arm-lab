import { useCallback, useEffect, useRef } from "react";
import { live } from "../../api/live";
import type { RobotJoint } from "../../api/types.gen";
import { refusal } from "../../state/arm";
import { grab, moveJoint, release, useByHand } from "../../state/byHand";
import { usePanel } from "../../state/panel";
import css from "./Operate.module.css";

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
  const finger = useRef(false); // still down after a second one took the focus, to press Stop
  const end = () => { finger.current = false; release(); draw(); };
  return (
    <input ref={input} type="range" aria-label={title} className={css.slider} min={low} max={high} step="any" defaultValue={0}
      disabled={why !== null} title={why ?? undefined}
      onPointerDown={() => { finger.current = true; grab(); }} onPointerUp={end} onPointerCancel={end} onBlur={() => { if (!finger.current) end(); }}
      onKeyDown={({ repeat }) => { if (!repeat) grab(); }} onKeyUp={end}
      onChange={({ target }) => moveJoint(name, Number(target.value))} />
  );
}
