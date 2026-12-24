import { beforeEach, expect, test, vi } from "vitest";
import { json, resetPanel, status } from "../test/panel";
import { command, refusal, stop, stoppable } from "./arm";
import { usePanel } from "./panel";

beforeEach(() => resetPanel());

test("a command is refused with the reason the person can act on", () => {
  const now = (over = {}) => ({ link: "open" as const, status: status(over) });
  expect(refusal("teleop_start", now())).toBeNull();
  expect(refusal("teleop_start", { link: "lost", status: status() })).toMatch(/connection/i);
  expect(refusal("teleop_start", now({ operator: false }))).toMatch(/control/);
  expect(refusal("teleop_start", now({ worker_stale: true }))).toMatch(/Restart/);
  expect(refusal("teleop_start", now({ transitioning: true }))).toMatch(/Wait/);
  expect(refusal("teleop_start", now({ mode: "setup" }))).toMatch(/Setup/);
  expect(refusal("teleop_start", now({ state: "DISCONNECTED" }))).toBe("Connect the arm first.");
  expect(refusal("rest_go", now({ state: "TELEOP" }))).toBe("Stop teleop first.");
  expect(refusal("teleop_start", now({ state: "ESTOP" }))).toBe("Unlock the arm first.");
  expect(refusal("sim_scene", now({ state: "IDLE" }))).toBe("Disconnect first.");
  expect(refusal("teleop_start", { link: "open", status: null })).toBeTruthy();
});

test("Stop is offered in every state in which something runs, without control too", () => {
  for (const state of ["TELEOP", "PARKING", "POLICY", "REPLAY", "RECORDING", "RESETTING", "SAVING"] as const) {
    expect(stoppable(state), state).toBe(true);
  }
  for (const state of ["DISCONNECTED", "IDLE", "ERROR", "ESTOP"] as const) expect(stoppable(state), state).toBe(false);
});

test("a refused command is told once, a failed stop stays", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => json({ type: "error", cmd: "x", code: "busy", message: "Not now." })));
  expect(await command("teleop_start")).toBe(false);
  expect(usePanel.getState().notices).toMatchObject([{ text: "Not now.", sticky: false }]);
  await stop();
  expect(usePanel.getState().notices.at(-1)).toMatchObject({ sticky: true, source: "stop" });
});
