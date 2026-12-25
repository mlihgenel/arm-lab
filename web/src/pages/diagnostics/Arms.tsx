import type { PanelStatus, RobotDescription } from "../../api/types.gen";
import type { Config } from "../../state/config";
import { heat, lowness, titleOf } from "../../state/health";
import { hottest } from "../../state/measure";
import { text } from "../../text/en";
import { Panel } from "../../ui";
import { Calibration } from "./Calibration";
import css from "./Diagnostics.module.css";
import { show, Trend } from "./Trend";

const words = text.diagnostics;
export interface Part { status: PanelStatus; config: Config | null; robot: RobotDescription | null; link: string }

function Arm({ arm, status, config, robot, link }: Part & { arm: string }) {
  const port = (arm === "follower" ? config?.robot : config?.teleop)?.port, there = status.ports[arm];
  const volts = status.voltage_v[arm], servos = Object.entries(status.temp_c[arm] ?? {}), top = hottest(status.temp_c[arm]);
  const health = status.health_samples?.[arm], limits = config?.voltage_v?.[arm], hot = config?.temperature_c;
  const age = health?.age_ms == null ? words.never : health.live && link === "open" ? words.measured(health.age_ms / 1000) : words.last(health.age_ms / 1000);
  return (
    <Panel title={words.arms[arm] ?? arm}>
      <p className={css.hint}>{age}</p>
      {port && <p className={css.hint}>{`${words.port}: `}<span className={css.mono}>{port}</span>{` · ${port.includes("://") ? words.virtual : there === undefined ? words.none : there ? words.plugged : words.unplugged}`}</p>}
      <Trend name={`volts.${arm}`} title={words.volts} value={volts} unit=" V" digits={1} least={1} tone={lowness(volts, limits)} levels={words.lows} note={limits && words.voltLimits(limits.warn, limits.stop)} />
      <Trend name={`hottest.${arm}`} title={words.heat} value={top?.[1]} unit=" °C" least={5} tone={heat(top?.[1], hot)} note={hot && words.heatLimits(hot.warn, hot.stop)} />
      {servos.length > 0 && <><h3>{words.servos}</h3>
        <ul className={css.servos}>{servos.map(([joint, value]) => <li key={joint} data-tone={heat(value, hot) ?? undefined}><span>{titleOf(robot, joint)}</span><b>{show(value, " °C", 0)}</b></li>)}</ul></>}
      {health && health.suspect_joints.length > 0 && <p className={css.bad}>{words.suspect(health.suspect_joints.map((joint) => titleOf(robot, joint)).join(", "))}</p>}
    </Panel>
  );
}
export function Arms(part: Part) {
  return <>
    <div className={css.halves}><Arm arm="follower" {...part} /><Arm arm="leader" {...part} /></div>
    <Calibration {...part} />
  </>;
}
