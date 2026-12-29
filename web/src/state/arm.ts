import { send } from "../api/commands";
import allowed from "../api/allowed.gen.json";
import { api } from "../api/http";
import type { CommandType, PanelStatus } from "../api/types.gen";
import { text } from "../text/en";
import { drop } from "./byHand";
import { uncalibratedNow } from "./config";
import { recordEvent } from "./events";
import { dismiss, notify, usePanel } from "./panel";

export type State = PanelStatus["state"];
const STOPPABLE: readonly State[] = ["TELEOP", "PARKING", "POLICY", "REPLAY", "RECORDING", "RESETTING", "SAVING"];
export const stoppable = (state: State) => STOPPABLE.includes(state);
/** The agent goes from the real arm to the simulated one, or back. */
export const switching = (status: PanelStatus) => Boolean(status.switch && !["done", "failed"].includes(status.switch.step));
/** Doing nothing that a switch of the arm or of its scene would spoil. */
export const switchable = (state: string) => ["DISCONNECTED", "IDLE", "TELEOP", "ERROR"].includes(state);
export const connected = (state: State | "") => !["", "DISCONNECTED", "CONNECTING", "ERROR"].includes(state);

/** A simulated arm whose real leader is not plugged in. It needs none: the sliders move it. */
export const leaderAway = ({ sim, ports }: PanelStatus) => sim && ports.leader === false;

interface Known { link: "connecting" | "open" | "lost"; status: PanelStatus | null }

/** Why this tab may not tell the agent anything now. */
function closed({ link, status }: Known): string | null {
  const why = text.why;
  if (link !== "open" || !status) return why.link;
  if (status.mode === "setup") return why.setup;
  if (status.worker_stale) return why.stale;
  if (status.transitioning || switching(status)) return why.wait;
  return status.operator ? null : why.control;
}

/** Why the agent would refuse this command now, in words for the person. Null: it may be sent. */
export function refusal(command: CommandType, known: Known): string | null {
  const why = text.why;
  const { status } = known;
  const shut = closed(known);
  if (shut || !status) return shut;
  const bare = command === "connect" && !status.sim ? uncalibratedNow()[0] : undefined;
  if (bare) return why.calibrate(bare);
  if (status.leader_missing && ["teleop_start", "record_start"].includes(command)) return leaderAway(status) ? why.leaderAway : why.noLeader;
  if (command === "sim_leader" && leaderAway(status)) return why.leaderAway;
  if ((allowed[status.state] as string[]).includes(command)) return null;
  return (status.state === "DISCONNECTED" || !allowed.DISCONNECTED.includes(command) ? why.states[status.state] : null)
    ?? why.disconnect;
}
export const useRefusal = (command: CommandType) => usePanel((panel) => refusal(command, panel));

/** Send a command; a refusal is shown. True when the agent did it. */
export async function command(type: CommandType, args: Record<string, unknown> = {}): Promise<boolean> {
  try { await send(type, args); } catch (error) {
    notify({ text: (error as Error).message, source: type });
    return false;
  }
  dismissCommand(type);
  recordEvent(text.activity.history.command(type));
  return true;
}

/** Why the simulated arm does not get another scene now. */
export const sceneRefusal = (known: Known) =>
  closed(known) ?? (switchable(known.status!.state) ? null : text.why.states[known.status!.state] ?? text.why.disconnect);
/** The simulated arm gets this scene. If it is connected the agent lets it go, changes the scene and
 *  connects it again; the status says how far it is. True when the agent does it. */
export async function chooseScene(scene: string): Promise<boolean> {
  if (usePanel.getState().status?.state === "DISCONNECTED") return command("sim_scene", { scene });
  try { await api("/api/target", { method: "POST", body: { to: "sim", leave: null, scene }, timeout: 15_000 }); } catch (error) {
    notify({ text: (error as Error).message, source: "target" });
    return false;
  }
  dismiss(({ source }) => source === "target");
  return true;
}

/** Restore exactly the scene change still offered by the agent. */
export async function putSceneBack(undo: string): Promise<boolean> {
  try { await api("/api/target", { method: "POST", body: { to: "sim", leave: null, undo }, timeout: 15_000 }); }
  catch (error) { notify({ text: (error as Error).message, source: "target" }); return false; }
  return true;
}

export const dismissCommand = (type: CommandType) => dismiss(({ source }) => source === type);

/** Stop what runs; the arm holds its position. Any tab may, also without control. */
export async function stop() {
  drop(); // what a slider still asks for
  try { await api("/api/stop", { method: "POST" }); } catch (error) {
    notify({ text: `${text.stop.failed} ${(error as Error).message}`, sticky: true, source: "stop" });
    return;
  }
  recordEvent(text.activity.history.command("stop"));
  dismiss(({ source }) => source === "stop");
}
