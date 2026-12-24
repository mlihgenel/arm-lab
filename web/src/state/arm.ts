import { send } from "../api/commands";
import allowed from "../api/allowed.gen.json";
import { api } from "../api/http";
import type { CommandType, PanelStatus } from "../api/types.gen";
import { text } from "../text/en";
import { dismiss, notify, usePanel } from "./panel";

export type State = PanelStatus["state"];
const STOPPABLE: readonly State[] = ["TELEOP", "PARKING", "POLICY", "REPLAY", "RECORDING", "RESETTING", "SAVING"];
export const stoppable = (state: State) => STOPPABLE.includes(state);
/** The agent goes from the real arm to the simulated one, or back. */
export const switching = (status: PanelStatus) => Boolean(status.switch && !["done", "failed"].includes(status.switch.step));
export const connected = (state: State | "") => !["", "DISCONNECTED", "CONNECTING", "ERROR"].includes(state);

interface Known { link: "connecting" | "open" | "lost"; status: PanelStatus | null }

/** Why the agent would refuse this command now, in words for the person. Null: it may be sent. */
export function refusal(command: CommandType, { link, status }: Known): string | null {
  const why = text.why;
  if (link !== "open" || !status) return why.link;
  if (status.mode === "setup") return why.setup;
  if (status.worker_stale) return why.stale;
  if (status.transitioning || switching(status)) return why.wait;
  if (!status.operator) return why.control;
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
  return true;
}

export const dismissCommand = (type: CommandType) => dismiss(({ source }) => source === type);

/** Stop what runs; the arm holds its position. Any tab may, also without control. */
export async function stop() {
  try { await api("/api/stop", { method: "POST" }); } catch (error) {
    notify({ text: `${text.stop.failed} ${(error as Error).message}`, sticky: true, source: "stop" });
    return;
  }
  dismiss(({ source }) => source === "stop");
}
