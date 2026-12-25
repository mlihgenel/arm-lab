import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test, vi } from "vitest";
import { App } from "../App";
import { live } from "../api/live";
import { resetConfig } from "../state/config";
import { usePanel } from "../state/panel";
import { ack, json, resetPanel, robot, screenWidth, status } from "../test/panel";

vi.mock("../stage/loadRenderer", () => ({ loadRenderer: async () => null }));
let sent: [string, unknown][];
let answer: () => Response;

beforeEach(() => {
  localStorage.clear();
  screenWidth(1366);
  location.hash = "#/operate";
  sent = [];
  answer = () => json({ ok: true, switch: "abc" }, 202);
  resetConfig();
  vi.spyOn(live, "camera").mockReturnValue(() => {});
  vi.spyOn(live, "joints").mockReturnValue(() => {});
  vi.stubGlobal("fetch", vi.fn(async (path: string, init?: RequestInit) => {
    if (path === "/api/robot") return json(robot);
    if (path === "/api/config") return json({ generation: 1, mode: "run", sim_switch_available: true, sim_switch: null });
    if (init?.method === "POST" && path !== "/api/session/ping") sent.push([path, init.body ? JSON.parse(String(init.body)) : null]);
    return path === "/api/target" ? answer() : ack("stop");
  }));
});
type Over = Parameters<typeof status>[0];
async function show(over: Over = {}) {
  resetPanel(over);
  render(<App />);
  await act(async () => {});
}
const become = (over: Over) => act(async () => usePanel.setState({ status: status(over) }));
const target = (name: string) => screen.getByRole("radio", { name }) as HTMLButtonElement;
const dialog = () => within(screen.getByRole("dialog"));
const dock = () => within(screen.getByRole("group", { name: "Controls" }));
const switching = (step: string, message: string | null = null) => ({ switch: { id: "abc", to: "sim", step, message } }) as Over;

test("the real arm moves to rest and switches after one question", async () => {
  await show();
  await userEvent.click(target("Simulation"));
  expect(sent).toEqual([]);
  expect(dialog().getByText(/moves to its rest pose, then lets go/)).toBeTruthy();
  await userEvent.click(dialog().getByRole("button", { name: "Move to rest and switch" }));
  expect(sent).toEqual([["/api/target", { to: "sim", leave: "rest" }]]);
});
test("the question says that teleop stops first", async () => {
  await show({ state: "TELEOP", job: { phase: "follow" } });
  await userEvent.click(target("Simulation"));
  expect(dialog().getByText(/Teleop stops first/)).toBeTruthy();
});
test("the switch dialog warns that the arm drops without a rest pose", async () => {
  await show({ rest: { available: false, valid: false, positions: {} } });
  await userEvent.click(target("Simulation"));
  expect(dialog().getByText(/will drop when it lets go/)).toBeTruthy();
  expect(dialog().queryByRole("button", { name: "Move to rest and switch" })).toBeNull();
  await userEvent.click(dialog().getByRole("button", { name: "Let go and switch" }));
  expect(sent).toEqual([["/api/target", { to: "sim", leave: "release" }]]);
});
test("after a problem the arm is only let go", async () => {
  await show({ state: "ERROR" });
  await userEvent.click(target("Simulation"));
  expect(dialog().queryByRole("button", { name: "Move to rest and switch" })).toBeNull();
  expect(dialog().getByRole("button", { name: "Let go and switch" })).toBeTruthy();
});
test.each([["the simulated arm", { sim: true }, "Real arm", "real"], ["an arm that is not connected", { state: "DISCONNECTED" }, "Simulation", "sim"]] as [string, Over, string, string][])(
  "%s is switched without a question", async (_, over, to, name) => {
    await show(over);
    await userEvent.click(target(to));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(sent).toEqual([["/api/target", { to: name, leave: null }]]);
  });
test.each(["RECORDING", "RESETTING", "SAVING", "POLICY", "REPLAY", "PARKING", "CONNECTING", "ESTOP"] as const)("in %s the arm cannot be switched", async (state) => {
  await show({ state });
  expect(target("Simulation").disabled).toBe(true);
});
test("the question goes when the arm does something else", async () => {
  await show();
  await userEvent.click(target("Simulation"));
  await become({ state: "ESTOP" });
  expect(screen.queryByRole("dialog")).toBeNull();
});
test("while it switches the step is shown, Stop works and nothing else can start", async () => {
  await show({ state: "DISCONNECTED", ...switching("starting") });
  expect(dock().getByText("Switching to simulation")).toBeTruthy();
  expect(dock().getByText("Starting the simulation…")).toBeTruthy();
  expect(dock().queryByRole("button", { name: "Connect" })).toBeNull();
  expect(target("Real arm").disabled).toBe(true);
  await userEvent.click(dock().getByRole("button", { name: "Stop" }));
  expect(sent).toEqual([["/api/stop", null]]);
});
test("while the scene changes the dock does not speak of another arm", async () => {
  const change = (step: string) => ({ sim: true, state: "DISCONNECTED", switch: { id: "abc", to: "sim", step, message: null, scene: "pencil" } }) as Over;
  await show(change("starting"));
  expect(dock().getByText("Changing the scene")).toBeTruthy();
  expect(dock().getByText("Setting the table…")).toBeTruthy();
  await become(change("connecting"));
  expect(dock().getByText("Connecting…")).toBeTruthy();
});
test("how a switch failed is shown, but not twice after an E-STOP", async () => {
  await show(switching("failed", "Stopped. The arm was not switched."));
  expect(screen.getByText("Stopped. The arm was not switched.")).toBeTruthy();
  await become({ state: "ESTOP", ...switching("failed", "Emergency stop. The arm was not switched.") });
  expect(screen.queryByText("Emergency stop. The arm was not switched.")).toBeNull();
});
test("a refusal is shown", async () => {
  answer = () => json({ ok: false, error: "Finish queued or running jobs before switching the arm.", code: "busy" }, 409);
  await show({ state: "DISCONNECTED" });
  await userEvent.click(target("Simulation"));
  expect(await screen.findByText("Finish queued or running jobs before switching the arm.")).toBeTruthy();
});
test("without arms the real one leads to the setup", async () => {
  vi.mocked(fetch).mockImplementation(async (path) => json(path === "/api/robot" ? robot : { generation: 1, mode: "run", sim_switch_available: false, needs_setup: true }));
  await show({ sim: true, state: "DISCONNECTED" });
  await userEvent.click(target("Real arm"));
  expect(dialog().getByText(/not set up/)).toBeTruthy();
  expect(sent).toEqual([]);
  await userEvent.click(dialog().getByRole("button", { name: "Set up your arms" }));
  expect(location.hash).toBe("#/setup");
});
