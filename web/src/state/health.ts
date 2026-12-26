import type { PanelStatus, RobotDescription } from "../api/types.gen";
import { text } from "../text/en";
import { connected } from "./arm";
import type { Config } from "./config";
import type { Doctor } from "./doctor";
import { hottest } from "./measure";
import { cameraProblem } from "./panel";

const words = text.diagnostics;
export type Tab = keyof typeof words.tabs;
export interface Finding { key: string; tone: "ok" | "off" | "warn" | "stop"; text: string; tab?: Tab; fix?: "reopen" | "operate" }
interface Known { link: string; status: PanelStatus | null; config: Config | null; robot: RobotDescription | null; doctor: Doctor | null }

/** How bad a value is by the limits of this device; undefined limits judge nothing. */
export const lowness = (volts: number | null | undefined, limits?: { warn: number; stop: number }) =>
  (volts == null || !limits ? null : volts <= limits.stop ? "stop" : volts <= limits.warn ? "warn" : null);
export const heat = (value: number | undefined, limits?: { warn: number; stop: number }) =>
  (value === undefined || !limits ? null : value >= limits.stop ? "stop" : value >= limits.warn ? "warn" : null);
export const titleOf = (robot: RobotDescription | null, joint: string) => robot?.joints.find(({ name }) => name === joint)?.title ?? joint;

const PLACES: Record<string, Tab> = { save_failed: "computer", arm_missing: "connection", link_lost: "connection", sim_lost: "connection" };
/** What the agent said about its failure; the simulation explains some of them better itself. */
export function failureText({ failure_hint: hint, message, state, sim }: PanelStatus): string {
  if (hint && message && (hint === "sim_lost" || (sim && hint === "port_swap"))) return message;
  return (hint && text.hints[hint]) || message || (state === "ESTOP" ? words.stopped : words.broken);
}

const LATE_MS = 10_000; // each arm is measured about once a second
/** What is wrong, the worst first, each cause once; or one line that says how things are. */
export function findings({ link, status, config, robot, doctor }: Known): Finding[] {
  const one = (key: string, text: string, more: Partial<Finding> = {}): Finding[] => [{ key, tone: "off", text, ...more }];
  if (link !== "open" || !status) return one("unknown", words.unknown, { tab: "connection" });
  if (status.mode === "setup") return one("setup", words.setup);
  if (status.worker_stale) return one("stale", words.stale, { tone: "stop", tab: "connection" });
  const list: Finding[] = [], hint = status.failure_hint, on = connected(status.state);
  if (hint || status.state === "ERROR" || status.state === "ESTOP") list.push({ key: "failure", tone: "stop", text: failureText(status), tab: (hint && PLACES[hint]) || "arms" });
  if (on || list.length) {
    for (const [name, camera] of Object.entries(status.cameras)) {
      const problem = cameraProblem(status, name);
      if (problem) list.push({ key: `camera.${name}`, tone: "stop", text: words.camera(name, problem), tab: "cameras", fix: "reopen" });
      else if (on && !camera.ready) list.push({ key: `camera.${name}`, tone: "warn", text: words.waiting(name), tab: "cameras" });
    }
    for (const [arm, { match }] of Object.entries(status.calibration)) {
      if (match === false && hint !== "calib_mismatch") list.push({ key: `calibration.${arm}`, tone: "stop", text: words.calibration(arm), tab: "arms" });
    }
    const samples = status.health_samples ?? {}, live = (arm: string) => samples[arm]?.live !== false;
    for (const [arm, { age_ms: age, suspect_joints: suspect }] of on ? Object.entries(samples).filter(([arm]) => live(arm)) : []) {
      if (age != null && age > LATE_MS) list.push({ key: `late.${arm}`, tone: "warn", text: words.late(arm, age / 1000), tab: "arms" });
      if (suspect.length) list.push({ key: `suspect.${arm}`, tone: "warn", text: words.odd(arm, suspect.map((joint) => titleOf(robot, joint)).join(", ")), tab: "arms" });
    }
    for (const name of on ? Object.keys(config?.cameras ?? {}) : []) if (!(name in status.cameras)) list.push({ key: `camera.${name}`, tone: "warn", text: words.waiting(name), tab: "cameras" });
    for (const [arm, volts] of Object.entries(status.voltage_v)) {
      const tone = live(arm) && hint !== "undervolt" && lowness(volts, config?.voltage_v?.[arm]);
      if (tone) list.push({ key: `volts.${arm}`, tone, text: words.low(arm, volts!), tab: "arms" });
    }
    for (const [arm, servos] of Object.entries(status.temp_c)) {
      const top = hottest(servos), tone = live(arm) && hint !== "overtemp" && heat(top?.[1], config?.temperature_c);
      if (tone) list.push({ key: `heat.${arm}`, tone, text: words.hot(titleOf(robot, top![0]), arm, top![1]), tab: "arms" });
    }
  }
  if (doctor && (doctor.failed || doctor.warnings)) list.push({ key: "doctor", tone: doctor.failed ? "stop" : "warn", text: words.doctor(doctor.failed, doctor.warnings), tab: "computer" });
  if (list.length) return [...list.filter(({ tone }) => tone === "stop"), ...list.filter(({ tone }) => tone !== "stop")];
  if (!on) return one("connect", words.connect, { fix: "operate" });
  if (Object.values(status.health_samples ?? {}).some(({ live }) => live === false)) return one("old", words.old, { tab: "arms" });
  if (config && ["follower", ...(config.teleop && !status.leader_missing ? ["leader"] : [])].some((arm) => !status.health_samples?.[arm])) return one("unmeasured", words.unmeasured, { tab: "arms" });
  return config ? one("fine", words.fine, { tone: "ok" }) : one("unknown", words.unknown, { tab: "connection" });
}
