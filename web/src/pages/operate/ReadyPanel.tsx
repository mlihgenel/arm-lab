import type { PanelStatus, RobotDescription } from "../../api/types.gen";
import { command, connected, leaderAway, refusal } from "../../state/arm";
import { useConfig, type Config } from "../../state/config";
import { cameraProblem, usePanel, useStatus } from "../../state/panel";
import { useRobot } from "../../state/robot";
import { go } from "../../routes";
import { text } from "../../text/en";
import { CheckList, Panel, type CheckItem } from "../../ui";
import css from "./Operate.module.css";
import { SaveRestButton } from "./SaveRest";

const words = text.operate;
const checks = words.checks;

/** What must be right for the arm to work well, the worst joint and supply included. */
export function readiness(status: PanelStatus, config: Config | null, robot: RobotDescription | null): CheckItem[] {
  const on = connected(status.state);
  const items: CheckItem[] = [];
  if (!on) {
    for (const [arm, there] of Object.entries(status.ports)) {
      if (arm === "leader" && leaderAway(status)) continue; // nothing is wrong: the dock says how to go on
      items.push({ key: `port.${arm}`, ok: there, label: checks.usb(arm), hint: checks.cable(arm) });
    }
    const bare = status.sim ? [] : config?.uncalibrated ?? [];
    if (bare.length) items.push({ key: "uncalibrated", ok: false, label: checks.calibration, hint: checks.uncalibrated(bare), fix: { label: checks.calibrate, run: () => go(`setup/${bare[0]}`) } });
  }
  const calibration = Object.entries(status.calibration);
  const wrong = calibration.find(([, { match }]) => match === false)?.[0];
  if (wrong || (on && calibration.length)) {
    items.push({ key: "calibration", ok: !wrong, label: checks.calibration, hint: wrong && checks.calibrationBad(wrong) });
  }
  if (!on) return items;
  for (const [name, camera] of Object.entries(status.cameras)) {
    items.push({ key: `camera.${name}`, ok: !camera.problem && camera.ready, label: checks.camera(name), hint: camera.problem || checks.noPicture });
  }
  if (!status.sim) {
    const titles = new Map(robot?.joints.map(({ name, title }) => [name, title]));
    const hottest = Object.values(status.temp_c).flatMap(Object.entries).sort(([, a], [, b]) => b - a)[0];
    const hot = config?.temperature_c?.warn;
    if (hottest && hot !== undefined) {
      items.push({ key: "temperature", ok: hottest[1] < hot, label: checks.temperature, hint: checks.hot(titles.get(hottest[0]) ?? hottest[0], hottest[1]) });
    }
    for (const [arm, volts] of Object.entries(status.voltage_v)) {
      const low = config?.voltage_v?.[arm]?.warn;
      if (volts !== null && low !== undefined) items.push({ key: `voltage.${arm}`, ok: volts > low, label: checks.voltage(arm), hint: checks.low(arm, volts) });
    }
    items.push({ key: "rest", ok: status.rest.valid, label: checks.rest, hint: checks.restHint });
  }
  return items;
}

/** A camera that can be opened again gets a button. */
export function withReopen(items: CheckItem[], status: PanelStatus): CheckItem[] {
  if (refusal("camera_reconnect", { link: "open", status })) return items;
  return items.map((item) => (item.key.startsWith("camera.") && cameraProblem(status, item.key.slice("camera.".length))
    ? { ...item, fix: { label: text.camera.reopen, run: () => void command("camera_reconnect") } } : item));
}

export function ReadyPanel() {
  const status = usePanel((panel) => panel.status);
  const open = usePanel(({ link }) => link === "open");
  const config = useConfig();
  const robot = useRobot();
  const hz = useStatus((status) => status.hz, null);
  if (!status) return null;
  const items = withReopen(readiness(status, config, robot), status);
  const wrong = items.filter(({ ok }) => !ok);
  const stopped = status.state === "ERROR" || status.state === "ESTOP"; // the message above says why
  const now = open && connected(status.state); // old values would pass for those of this moment
  const torque = now ? status.torque : null;
  if (stopped && !wrong.length && torque === null) return null;
  return (
    <Panel title={words.ready} tone="glass" collapsible>
      {(!stopped || wrong.length > 0) && <CheckList items={wrong.length || !items.length ? wrong : [{ key: "all", ok: true, label: words.allReady }]} />}
      {torque !== null && <p className={css.fact}><span>{words.motors}</span><strong>{torque ? words.motorsOn : words.motorsOff}</strong></p>}
      {now && hz !== null && <p className={css.fact}><span>{words.facts}</span><span className={css.number}>{words.hz(hz)}</span></p>}
      {status.rest.valid && <SaveRestButton />}
    </Panel>
  );
}
