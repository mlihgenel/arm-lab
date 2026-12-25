import { text } from "../../text/en";
import { useConfig } from "../../state/config";
import { useStatus } from "../../state/panel";
import { ROLES } from "../../state/setupRules";
import { ChangeDevice } from "../../shell/ChangeDevice";
import { Panel } from "../../ui";
import type { Limits } from "../../state/settings";
import type { Part } from "./DeviceSections";
import css from "./Settings.module.css";

const words = text.settings;
const Rows = ({ rows }: { rows: [string, string][] }) => <dl className={css.facts}>{rows.map(([label, value]) => [<dt key={label}>{label}</dt>, <dd key={`${label}:`}>{value}</dd>])}</dl>;

export function Computers({ data: { targets } }: Part) {
  return (
    <Panel title={words.targets}>
      <p className={css.hint}>{words.targetsHint}</p>
      {targets.length ? <Rows rows={targets.map(({ name, ssh }) => [name, ssh])} /> : <p>{words.noTargets}</p>}
    </Panel>
  );
}
export function Device({ data: { device } }: Part) {
  const config = useConfig(), sim = useStatus((status) => status.sim, false);
  const arms = { follower: config?.robot, leader: config?.teleop };
  const where = ROLES.map((role): [string, string] => [words.arms[role], `${arms[role]?.port ?? words.unknown} · ${config?.uncalibrated?.includes(role) ? words.notCalibrated : arms[role]?.id ?? words.unknown}`]);
  return (
    <Panel title={words.sections.device}>
      {config?.needs_setup ? <><p>{words.noArms}</p><p><a href="#/setup">{words.setUp}</a></p></> : <>
        {!sim && <Rows rows={where} />}
        <p className={css.links}>{ROLES.map((role) => <a key={role} href={`#/setup/${role}`}>{words.calibrate(role)}</a>)}<a href="#/setup">{words.change}</a></p></>}
      <Rows rows={[...(config?.needs_setup ? [] : [[words.deviceFile, device.path ?? words.unknown] as [string, string]]), [words.controlRate, `${device.teleop_hz} Hz`]]} />
      <ChangeDevice />
    </Panel>
  );
}
export function Safety({ data: { safety } }: Part) {
  const span = (limits: Limits | undefined, unit: string) => (limits ? words.limits(limits.warn, limits.stop, unit) : words.unknown);
  return (
    <Panel title={words.sections.safety}>
      <p className={css.hint}>{words.safetyHint}</p>
      <Rows rows={[
        [words.estop, words.estops[safety.estop_mode ?? ""] ?? safety.estop_mode ?? words.unknown], [words.temperature, span(safety.temperature_c, "°C")],
        [words.follower, span(safety.voltage_v?.follower, "V")], [words.leader, span(safety.voltage_v?.leader, "V")]]} />
    </Panel>
  );
}
