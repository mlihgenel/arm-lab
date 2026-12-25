import { useMemo } from "react";
import type { RobotDescription } from "../../api/types.gen";
import { jointName, type Joints } from "../../state/episodes";
import { text } from "../../text/en";
import { Chart, type Series } from "../../ui";
import css from "./Episodes.module.css";

const words = text.episodes;
interface Props {
  joints: Joints; robot: RobotDescription | null; now: { command: Record<string, number>; measured: Record<string, number> };
  seconds: number; onSeek: (seconds: number) => void;
}

/** One chart for each joint: where it was told to go and where it was. */
export function JointCharts({ joints: { detail }, robot, now, seconds, onSeek }: Props) {
  const drawn = useMemo(() => detail.joints.map((name, i) => {
    const known = robot?.joints.find((joint) => joint.name === jointName(name));
    return {
      name: jointName(name), title: known?.title ?? jointName(name), unit: known?.unit === "percent" ? "%" : known?.unit === "deg" ? "°" : "",
      action: detail.action.map((row) => row[i] ?? null), state: detail.state.map((row) => row[i] ?? null),
    };
  }), [detail, robot]);
  return (
    <div className={css.charts}>
      {drawn.map(({ name, title, unit, action, state }) => (
        <JointChart key={name} title={title} unit={unit} x={detail.t} action={action} state={state}
          command={now.command[name]} measured={now.measured[name]} cursor={seconds} onCursor={onSeek} />))}
    </div>
  );
}

interface One {
  title: string; unit: string; x: number[]; action: (number | null)[]; state: (number | null)[];
  command: number | undefined; measured: number | undefined; cursor: number; onCursor: (x: number) => void;
}
function JointChart({ action, state, command, measured, unit, ...rest }: One) {
  const said = (value: number | undefined) => (value === undefined ? "–" : `${value.toFixed(1)}${unit}`);
  const lines = useMemo<Series[]>(() => [{ name: words.command, tone: "accent", values: action }, { name: words.measured, tone: "ink", values: state }], [action, state]);
  return <Chart unit={unit} series={lines} now={[said(command), said(measured)]} {...rest} />;
}
