import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test, vi } from "vitest";
import { App } from "../../App";
import { live } from "../../api/live";
import { resetConfig } from "../../state/config";
import { usePanel } from "../../state/panel";
import { setPrefs } from "../../state/prefs";
import { resetScenes } from "../../state/scenes";
import { ack, front, json, resetPanel, robot, screenWidth, status } from "../../test/panel";

// The simulated arm of a device whose real leader arm is not plugged in.
vi.mock("../../stage/loadRenderer", () => ({ loadRenderer: async () => null }));
let sent: Record<string, unknown>[];
type Over = Parameters<typeof status>[0];
const alone: Over = { sim: true, sim_scene: "cube", cameras: front, leader_missing: true, ports: { follower: true, leader: false }, movable: { pan: [-90, 90], jaw: [0, 100] } };

beforeEach(() => {
  localStorage.clear();
  setPrefs({ views: {} });
  screenWidth(1366);
  sent = [];
  resetScenes();
  resetConfig();
  vi.spyOn(live, "camera").mockReturnValue(() => {});
  vi.spyOn(live, "joints").mockReturnValue(() => {});
  vi.stubGlobal("fetch", vi.fn(async (path: string, init?: RequestInit) => {
    if (path === "/api/robot") return json(robot);
    if (path === "/api/config") return json({ sim_switch_available: true, sim_switch: null, generation: 1, mode: "run", teleop: { port: "/dev/tty.x" } });
    if (path === "/api/scenes") return json({ scenes: [] });
    if (path === "/api/datasets") return json({ datasets: [] });
    if (path.startsWith("/api/training")) return json({ runs: [], look: true, unknown: 0 });
    if (path === "/api/models") return json({ models: [] });
    if (path === "/api/cmd") { sent.push(JSON.parse(String(init!.body))); return ack("x"); }
    return json({ ok: true });
  }));
});
async function show(over: Over, page = "operate") {
  location.hash = `#/${page}`;
  resetPanel({ ...alone, ...over });
  render(<App />);
  await act(async () => {});
}
const dock = () => within(screen.getByRole("group", { name: "Controls" }));
const named = (name: string) => dock().queryByRole("button", { name: new RegExp(name) }) as HTMLButtonElement | null;

test("before connecting it says that the sliders will do", async () => {
  await show({ state: "DISCONNECTED", leader_missing: false, movable: {} });
  expect(dock().getByText(/leader arm is not plugged in\. Connect, then move the joints with the sliders/)).toBeTruthy();
  expect(named("Connect")!.disabled).toBe(false);
});
test("a leader that is not needed is no problem to look at", async () => {
  await show({ state: "DISCONNECTED", leader_missing: false, movable: {} });
  expect(screen.queryByText("The leader's USB cable is not plugged in.")).toBeNull();
  expect(screen.queryByText("Not ready")).toBeNull();
});
test("a real arm still needs it", async () => {
  await show({ sim: false, sim_scene: null, state: "DISCONNECTED", leader_missing: false, movable: {} });
  expect(screen.getByText("The leader's USB cable is not plugged in.")).toBeTruthy();
  expect(dock().queryByText(/sliders/)).toBeNull();
});
test("connected, the sliders are there and teleop is not offered", async () => {
  await show({});
  expect(screen.getAllByRole("slider").length).toBe(2);
  expect(dock().getByText(/leader arm is not plugged in\. Move the joints with the sliders under Joints/)).toBeTruthy();
  expect(named("Start teleop")).toBeNull();
  expect(named("Connect the leader")!.disabled).toBe(true);
});
test("once it is plugged in, one press connects it", async () => {
  await show({});
  act(() => usePanel.setState({ status: status({ ...alone, ports: { follower: true, leader: true } }) }));
  expect(dock().getByText(/leader arm is plugged in now/)).toBeTruthy();
  await userEvent.click(named("Connect the leader")!);
  expect(sent.map(({ type }) => type)).toEqual(["sim_leader"]);
});
test("with its leader the simulated arm is driven as before", async () => {
  await show({ leader_missing: false, ports: { follower: true, leader: true } });
  expect(named("Start teleop")!.disabled).toBe(false);
  expect(named("Connect the leader")).toBeNull();
});
test("Record says why nothing can be recorded and offers the leader", async () => {
  await show({ ports: { follower: true, leader: true } }, "record");
  expect(within(dock().getByRole("status")).getByText("Connect the leader arm first.")).toBeTruthy();
  expect(named("Start recording")?.disabled).toBe(true);
  expect(named("Rehearse")).toBeNull();
  await userEvent.click(named("Connect the leader")!);
  expect(sent.map(({ type }) => type)).toEqual(["sim_leader"]);
});
test("Record does not call it ready while the leader is missing", async () => {
  await show({}, "record");
  expect(within(dock().getByRole("status")).getByText("Plug in the leader arm first.")).toBeTruthy();
  expect(screen.queryByText("Everything is ready")).toBeNull();
  expect(screen.getByText("Episodes are recorded with the leader arm.")).toBeTruthy();
});
test("Home does not send anybody to look for the leader", async () => {
  await show({ state: "DISCONNECTED", leader_missing: false, movable: {} }, "home");
  expect(await screen.findByText(/Connect it, then move its joints with the sliders on Operate/)).toBeTruthy();
  expect(screen.queryByText(/Look at this first/)).toBeNull();
});

const lost = "The leader arm was not found. Plug in its USB cable, then press Connect again.";
test("an arm that was not found is told in one box, in plain words", async () => {
  await show({ sim: false, state: "ERROR", failure_hint: "arm_missing", message: lost, leader_missing: false });
  expect(screen.getAllByText(new RegExp("not found")).map((box) => box.textContent)).toEqual([lost]);
});
test("a switch that ended with the problem of the arm does not say it twice", async () => {
  const failed = { id: "1", to: "sim", step: "failed", scene: null } as const;
  await show({ state: "ERROR", failure_hint: "link_lost", message: "No answer.", leader_missing: false, switch: { ...failed, message: "No answer." } });
  expect(screen.getAllByText(/No answer\./)).toHaveLength(1);
});
test("another reason of a switch is still told", async () => {
  const failed = { id: "1", to: "sim", step: "failed", scene: null } as const;
  await show({ state: "ERROR", failure_hint: "link_lost", message: "No answer.", leader_missing: false, switch: { ...failed, message: "The simulation is selected." } });
  expect(screen.getByText("The simulation is selected.")).toBeTruthy();
});
