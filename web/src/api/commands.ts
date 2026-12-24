import { text } from "../text/en";
import { ApiError, api } from "./http";
import type { Ack, CommandType, PendingCommand } from "./types.gen";

const ESTOP_TRIES = 3;
const COMMAND_TIMEOUT_MS = 4000;
const RESULT_WAIT_MS = 20000;
const RESULT_POLL_MS = 500;

/** Emergency stop, tried until the agent confirms it. Needs no status socket and no control. */
export async function estop(): Promise<{ confirmed: boolean; reason: string }> {
  let reason = "";
  for (let i = 0; i < ESTOP_TRIES; i++) {
    try {
      const answer = await api<Ack>("/api/estop", { method: "POST" });
      if (answer.type === "ack") return { confirmed: true, reason: "" };
      reason = text.errors.unknown; // anything but an acknowledgement confirms nothing
    } catch (error) { reason = (error as Error).message; }
  }
  return { confirmed: false, reason };
}

/** Send a command once and wait for its result. When the connection drops, the result is asked
 * for again but the command is never repeated: it may have moved the arm already. */
export async function send(type: CommandType, args: Record<string, unknown> = {}): Promise<Ack> {
  const id = Array.from(crypto.getRandomValues(new Uint8Array(16)), (byte) => byte.toString(16).padStart(2, "0")).join("");
  try {
    const answer = await api<Ack | PendingCommand>("/api/cmd", {
      method: "POST", body: { type, args, v: 1, request_id: id }, timeout: COMMAND_TIMEOUT_MS,
    });
    if (answer.type === "ack") return answer;
  } catch (error) {
    if ((error as ApiError).status !== 0) throw error;
  }
  const deadline = performance.now() + RESULT_WAIT_MS;
  while (performance.now() < deadline) {
    await new Promise((resolve) => setTimeout(resolve, RESULT_POLL_MS));
    try {
      const answer = await api<Ack | PendingCommand>(`/api/cmd/${id}`, { timeout: 2000 });
      if (answer.type === "ack") return answer;
    } catch (error) {
      const { status, code } = error as ApiError;
      if (code !== null && code !== "net") throw error; // the command's own error
      if (status === 401 || status === 404) break; // the agent does not know it
    }
  }
  throw new ApiError(text.errors.unknown, 0, "unknown");
}
