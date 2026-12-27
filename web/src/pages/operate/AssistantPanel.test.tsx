import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test, vi } from "vitest";
import { App } from "../../App";
import { live } from "../../api/live";
import { resetConfig } from "../../state/config";
import { setPrefs } from "../../state/prefs";
import { resetScenes } from "../../state/scenes";
import { ack, front, json, resetPanel, robot, screenWidth, status } from "../../test/panel";

// Letting AI apps move the simulated arm, and what the panel says while one does.
vi.mock("../../stage/loadRenderer", () => ({ loadRenderer: async () => null }));
let sent: { type: string; args: unknown }[];
let asked: string[];
let keys: { access: string }[];
type Over = Parameters<typeof status>[0];
const sim: Over = { sim: true, sim_scene: "cube", cameras: front };
const quiet = { allowed: false, moving: null, call: null, ended: null, message: null };

beforeEach(() => {
  localStorage.clear();
  setPrefs({ views: {} });
  screenWidth(1366);
  [sent, asked, keys] = [[], [], [{ access: "act" }]];
  resetScenes();
  resetConfig();
  vi.spyOn(live, "camera").mockReturnValue(() => {});
  vi.spyOn(live, "joints").mockReturnValue(() => {});
  vi.stubGlobal("fetch", vi.fn(async (path: string, init?: RequestInit) => {
    asked.push(path);
    if (path === "/api/robot") return json(robot);
    if (path === "/api/config") return json({ sim_switch_available: true, sim_switch: null, generation: 1, mode: "run", teleop: { port: "/dev/tty.x" } });
    if (path === "/api/scenes") return json({ scenes: [] });
    if (path === "/api/datasets") return json({ datasets: [] });
    if (path.startsWith("/api/training")) return json({ runs: [], look: true, unknown: 0 });
    if (path === "/api/models") return json({ models: [] });
    if (path === "/api/assistant/keys") return json({ keys });
    if (path === "/api/cmd") { sent.push(JSON.parse(String(init!.body))); return ack("x"); }
    return json({ ok: true });
  }));
});
async function show(over: Over, page = "operate") {
  location.hash = `#/${page}`;
  resetPanel({ ...sim, ...over });
  render(<App />);
  await act(async () => {});
}
const choice = () => screen.queryByRole("radiogroup", { name: "Let AI apps move the simulated arm" });
const dock = () => within(screen.getByRole("group", { name: "Controls" }));

test("a person switches it on and off", async () => {
  await show({});
  await userEvent.click(within(choice()!).getByRole("radio", { name: "On" }));
  expect(sent.at(-1)).toMatchObject({ type: "assistant_allow", args: { on: true } });
  await act(async () => resetPanel({ ...sim, assistant: { ...quiet, allowed: true } }));
  await userEvent.click(within(choice()!).getByRole("radio", { name: "Off" }));
  expect(sent.at(-1)).toMatchObject({ type: "assistant_allow", args: { on: false } });
});
test("a lab without an app that may act does not see it", async () => {
  keys = [{ access: "look" }];
  await show({});
  expect(choice()).toBeNull();
});
test("what is on can always be switched off", async () => {
  keys = [];
  await show({ assistant: { ...quiet, allowed: true } });
  expect(choice()).toBeTruthy();
});
test("there is no such thing for a real arm", async () => {
  await show({ sim: false, sim_scene: null });
  expect(choice()).toBeNull();
  expect(asked).not.toContain("/api/assistant/keys");
});
test("a tab that only watches cannot switch it", async () => {
  await show({ operator: false });
  expect(within(choice()!).getByRole<HTMLInputElement>("radio", { name: "On" }).disabled).toBe(true);
});

const busy: Over = { assistant: { ...quiet, allowed: true, moving: "Claude", call: "c1" } };
test.each(["home", "operate", "record", "run", "datasets"])("who moves the arm is said on %s, and Stop is there", async (page) => {
  await show({ ...busy, state: "REPLAY", job: { phase: "playing" } }, page);
  const banner = within(screen.getByText("Claude is moving the simulated arm.", { selector: "[role=status] > p" }).parentElement!);
  await userEvent.click(banner.getByRole("button", { name: "Stop" }));
  expect(asked).toContain("/api/stop");
});
test("the dock does not call it the episode that a person loaded", async () => {
  await show({ ...busy, state: "REPLAY", replay: { id: "r1", dataset: "cubes", episode: 2, notes: [] } });
  expect(dock().getByText("Claude is moving the simulated arm.")).toBeTruthy();
  expect(dock().queryByText(/cubes/)).toBeNull();
});
