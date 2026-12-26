import { act, fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test, vi } from "vitest";
import { App } from "../../App";
import { live, type Joints } from "../../api/live";
import { setForm } from "../../state/recording";
import { usePanel } from "../../state/panel";
import { setPrefs } from "../../state/prefs";
import { resetScenes } from "../../state/scenes";
import { resetConfig } from "../../state/config";
import { ack, front, json, resetPanel, robot, screenWidth, status } from "../../test/panel";

vi.mock("../../stage/loadRenderer", () => ({ loadRenderer: async () => null }));
let sent: { path: string; body: Record<string, unknown> | null }[];
let config: Record<string, unknown>;
let scenes: Record<string, unknown>[];
let listeners: Set<(joints: Joints) => void>;
const tellJoints = (joints: Joints) => listeners.forEach((tell) => tell(joints));

beforeEach(() => {
  vi.useRealTimers();
  localStorage.clear();
  setPrefs({ views: {} });
  screenWidth(1366);
  location.hash = "#/operate";
  sent = [];
  scenes = [];
  resetScenes();
  listeners = new Set();
  config = { sim_switch_available: true, sim_switch: null, generation: 1, mode: "run",
    temperature_c: { warn: 65, stop: 70 }, voltage_v: { follower: { warn: 11, stop: 10.5 }, leader: { warn: 4.6, stop: 4.3 } } };
  resetConfig();
  vi.spyOn(live, "camera").mockReturnValue(() => {});
  vi.spyOn(live, "joints").mockImplementation((tell) => { listeners.add(tell); return () => { listeners.delete(tell); }; });
  vi.stubGlobal("fetch", vi.fn(async (path: string, init?: RequestInit) => {
    if (path === "/api/robot") return json(robot);
    if (path === "/api/config") return json(config);
    if (path === "/api/scenes") return json({ scenes });
    sent.push({ path, body: init?.body ? JSON.parse(String(init.body)) : null });
    return path === "/api/cmd" || path === "/api/stop" ? ack("x") : json({ ok: true });
  }));
});
async function show(over: Parameters<typeof status>[0] = {}) {
  resetPanel({ cameras: front, ...over });
  render(<App />);
  await act(async () => {});
}
const become = (over: Parameters<typeof status>[0]) => act(() => usePanel.setState({ status: status({ cameras: front, ...over }) }));
const dock = () => within(screen.getByRole("group", { name: "Controls" }));
const button = (name: string | RegExp) => dock().getByRole("button", { name }) as HTMLButtonElement;
const commands = () => sent.filter(({ path }) => path === "/api/cmd").map(({ body }) => ({ type: body!.type, args: body!.args }));

test("dock: DISCONNECTED offers Connect and says what it does", async () => {
  await show({ state: "DISCONNECTED" });
  expect(dock().getByText(/motors switch on and hold/)).toBeTruthy();
  expect(button("Stop").disabled).toBe(true);
  await userEvent.click(button("Connect"));
  expect(commands()).toEqual([{ type: "connect", args: {} }]);
});
test("dock: a cable that is missing is named before connecting", async () => {
  await show({ state: "DISCONNECTED", ports: { follower: true, leader: false } });
  expect(screen.getByText("The leader's USB cable is not plugged in.")).toBeTruthy();
});
test("dock: CONNECTING has nothing to press", async () => {
  await show({ state: "CONNECTING" });
  expect(dock().getByText("Connecting…")).toBeTruthy();
  expect(dock().queryByRole("button", { name: /Connect|Start/ })).toBeNull();
});
test("dock: IDLE offers Start teleop and Go to rest", async () => {
  await show();
  await userEvent.click(button("Start teleop"));
  await userEvent.click(button("Go to rest"));
  expect(commands().map(({ type }) => type)).toEqual(["teleop_start", "rest_go"]);
});
test("dock: without a rest pose IDLE offers to save one, after a question", async () => {
  await show({ rest: { available: false, valid: false, positions: {} } });
  expect(dock().queryByRole("button", { name: "Go to rest" })).toBeNull();
  await userEvent.click(button("Save rest pose"));
  expect(commands()).toEqual([]);
  await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Save this pose" }));
  expect(commands()).toEqual([{ type: "rest_save", args: {} }]);
});
test("dock: TELEOP offers only Stop", async () => {
  await show({ state: "TELEOP", job: { phase: "follow" } });
  expect(dock().getByText("Following the leader")).toBeTruthy();
  expect(dock().getAllByRole("button")).toHaveLength(1);
  await userEvent.click(button("Stop"));
  expect(sent.map(({ path }) => path)).toContain("/api/stop");
});
test("dock: Stop works without control", async () => {
  await show({ state: "TELEOP", operator: false });
  expect(button("Stop").disabled).toBe(false);
});
test("dock: PARKING can be stopped", async () => {
  await show({ state: "PARKING", job: { phase: "parking" } });
  expect(dock().getByText("Moving to the rest pose…")).toBeTruthy();
  expect(button("Stop").disabled).toBe(false);
});
test("dock: ERROR offers to connect again", async () => {
  await show({ state: "ERROR", failure_hint: "link_lost" });
  await userEvent.click(button("Connect again"));
  expect(commands()[0]!.type).toBe("connect");
});
test("dock: ESTOP moves nothing", async () => {
  await show({ state: "ESTOP" });
  expect(dock().getByText("Unlock the arm first.")).toBeTruthy();
  expect(dock().queryByRole("button", { name: /Start|Rest|Connect/ })).toBeNull();
  expect(screen.getByRole("button", { name: "Unlock" })).toBeTruthy();
});
test("dock: a recording says that Stop discards the episode", async () => {
  await show({ state: "RECORDING", job: { phase: "recording", dataset: "a" } });
  expect(button("Stop and discard").disabled).toBe(false);
});
test("the second click of a double click never presses the next action", async () => {
  await show({ state: "TELEOP", job: { phase: "follow" } });
  become({ state: "IDLE" });
  expect(button("Start teleop").disabled).toBe(true);
  await act(() => new Promise((resolve) => setTimeout(resolve, 850)));
  expect(button("Start teleop").disabled).toBe(false);
  fireEvent.click(button("Start teleop"), { detail: 2 });
  expect(commands()).toEqual([]);
});
test("a tab without control sees why it cannot start", async () => {
  await show({ operator: false });
  expect(button("Start teleop").disabled).toBe(true);
  expect(dock().getByText(/Take control first/)).toBeTruthy();
});

test("the question says that letting go drops the arm, also with a rest pose", async () => {
  await show({});
  fireEvent.click(screen.getByRole("button", { name: "Disconnect" }));
  expect(screen.getByRole("dialog").textContent).toMatch(/moves to its rest pose.*Let go and disconnect.*drops/);
});

test("Disconnect is in the top bar and asks first", async () => {
  await show();
  await userEvent.click(screen.getByRole("button", { name: "Disconnect" }));
  const dialog = within(screen.getByRole("dialog"));
  expect(dialog.getByRole("button", { name: "E-STOP" })).toBeTruthy();
  await userEvent.click(dialog.getByRole("button", { name: "Move to rest, then disconnect" }));
  expect(commands()).toEqual([{ type: "disconnect", args: { park: true } }]);
});
test("without a usable rest pose, or after an emergency stop, only letting go is offered, with a warning", async () => {
  await show({ state: "ESTOP" });
  await userEvent.click(screen.getByRole("button", { name: "Disconnect" }));
  const dialog = within(screen.getByRole("dialog"));
  expect(dialog.getByText(/The arm will drop/)).toBeTruthy();
  expect(dialog.queryByRole("button", { name: /Move to rest/ })).toBeNull();
  await userEvent.click(dialog.getByRole("button", { name: "Let go and disconnect" }));
  expect(commands()).toEqual([{ type: "disconnect", args: { park: false } }]);
});
test("the simulated arm disconnects without a question", async () => {
  await show({ sim: true });
  await userEvent.click(screen.getByRole("button", { name: "Disconnect" }));
  expect(commands()).toEqual([{ type: "disconnect", args: { park: false } }]);
});
test("the disconnect question closes when the arm starts to move", async () => {
  await show();
  await userEvent.click(screen.getByRole("button", { name: "Disconnect" }));
  become({ state: "TELEOP" });
  expect(screen.queryByRole("dialog")).toBeNull();
});

test("a device without a real arm has nothing to switch", async () => {
  config.sim_switch_available = false;
  await show({ sim: true, state: "DISCONNECTED" });
  expect(screen.queryByRole("radiogroup", { name: "Arm" })).toBeNull();
});

test("joint values are written without drawing the page again", async () => {
  await show({ state: "TELEOP" });
  const row = screen.getByRole("row", { name: /Shoulder pan/ });
  act(() => tellJoints({ follower: { pan: 12.34 }, leader: { pan: 20 } }));
  expect(row.textContent).toContain("12.3");
  expect(row.textContent).toContain("20.0");
  expect(screen.getByRole("row", { name: /Shoulder pan/ })).toBe(row);
  become({ state: "DISCONNECTED" });
  expect(screen.getByRole("row", { name: /Shoulder pan/ }).textContent).not.toContain("12.3");
});

test("Ready names what is wrong", async () => {
  await show({
    calibration: { follower: { id: "a", sha256: null, diff: {}, match: false }, leader: { id: "a", sha256: null, diff: {}, match: true } },
    temp_c: { follower: { jaw: 66 } }, voltage_v: { follower: 10.8, leader: 5 },
  });
  expect(screen.getByText("The calibration of the follower does not match its motors.")).toBeTruthy();
  expect(await screen.findByText("Gripper is hot: 66 °C.")).toBeTruthy();
  expect(screen.getByText("The follower's supply is low: 10.8 V.")).toBeTruthy();
});

test("Ready is one line when nothing is wrong", async () => {
  await show({ calibration: { follower: { id: "a", sha256: null, diff: {}, match: true } } });
  expect(screen.getByText("Everything is ready")).toBeTruthy();
  expect(screen.queryByText("Calibration")).toBeNull();
  become({ rest: { available: false, valid: false, positions: {} } });
  expect(screen.getByText("Without one the arm drops when it lets go.")).toBeTruthy();
  expect(screen.queryByText("Everything is ready")).toBeNull();
});

test.each(["ERROR", "ESTOP"] as const)("nothing claims to be ready in %s", async (state) => {
  await show({ state, ports: { follower: true, leader: true } });
  expect(screen.queryByText("Everything is ready")).toBeNull();
});

test("simulation: reset and gripper while connected, and a scene that is only chosen while disconnected", async () => {
  await show({ sim: true, sim_scene: "cube", sim_gripper_turn: 0 });
  await userEvent.click(screen.getByRole("button", { name: "Reset scene" }));
  await userEvent.click(screen.getByRole("button", { name: "Turn gripper 90°" }));
  expect(commands()).toEqual([{ type: "sim_reset", args: {} }, { type: "sim_gripper", args: { turn: 270 } }]);
  become({ sim: true, sim_scene: "cube", state: "DISCONNECTED" });
  await userEvent.click(screen.getByRole("radio", { name: "Pencil" }));
  expect(commands().at(-1)).toEqual({ type: "sim_scene", args: { scene: "pencil" } });
});
test.each(["IDLE", "TELEOP", "ERROR"] as const)("simulation: in %s another scene is one press", async (state) => {
  await show({ sim: true, sim_scene: "cube", state });
  await userEvent.click(screen.getByRole("radio", { name: "Pencil" }));
  expect(commands()).toEqual([]);
  expect(sent.at(-1)).toEqual({ path: "/api/target", body: { to: "sim", leave: null, scene: "pencil" } });
});
test.each(["CONNECTING", "PARKING", "ESTOP"] as const)("simulation: in %s the scene stays", async (state) => {
  await show({ sim: true, sim_scene: "cube", state });
  expect((screen.getByRole("radio", { name: "Pencil" }) as HTMLButtonElement).disabled).toBe(true);
});
const own = (name: string, title: string, more = {}) => ({ name, title, task: `Do ${title}`, builtin: false, revision: "r", problem: null, ...more });
const known = [{ ...own("cube", "Cube in the bin"), builtin: true }, { ...own("pencil", "Pencil in the holder"), builtin: true }];
test("simulation: a scene of the user is chosen from a list", async () => {
  scenes = [...known, own("desk", "Tidy desk"), own("old", "", { problem: "line 3: \"look\" stands twice" })];
  await show({ sim: true, sim_scene: "cube", state: "DISCONNECTED" });
  const list = screen.getByRole("combobox", { name: "Scene" }) as HTMLSelectElement;
  expect([...list.options].map(({ text, disabled }) => [text, disabled])).toEqual([["Cube", false], ["Pencil", false], ["Tidy desk", false], ["old", true]]);
  expect(screen.getByText(/old.*stands twice/)).toBeTruthy();
  await userEvent.selectOptions(list, "desk");
  expect(commands()).toEqual([{ type: "sim_scene", args: { scene: "desk" } }]);
  become({ sim: true, sim_scene: "desk" });
  expect(list.value).toBe("desk");
});
test("simulation: a file that was put there meanwhile is in the list after disconnecting", async () => {
  scenes = known;
  await show({ sim: true, sim_scene: "cube" });
  expect(screen.queryByRole("combobox", { name: "Scene" })).toBeNull();
  scenes = [...known, own("desk", "Tidy desk")];
  await act(async () => become({ sim: true, sim_scene: "cube", state: "DISCONNECTED" }));
  expect(await screen.findByRole("combobox", { name: "Scene" })).toBeTruthy();
});
test("simulation: a chosen scene that is not in the list any more is still named", async () => {
  scenes = [...known, own("desk", "Tidy desk")];
  await show({ sim: true, sim_scene: "gone", state: "DISCONNECTED" });
  expect((screen.getByRole("combobox", { name: "Scene" }) as HTMLSelectElement).value).toBe("gone");
});
test("simulation: the last scene of the user is still named after its file is gone", async () => {
  scenes = known;
  await show({ sim: true, sim_scene: "desk" });
  expect((screen.getByRole("combobox", { name: "Scene" }) as HTMLSelectElement).value).toBe("desk");
});
test("simulation: this panel does not change what the current panel's live view shows", async () => {
  await show({ sim: true, camera: { preview: "normal", preview_view: "table", preview_angle: "behind", problem: null } });
  expect(screen.queryByRole("radio", { name: "Recorded" })).toBeNull();
  expect(screen.queryByRole("radio", { name: "Side" })).toBeNull();
});

const loaded = { id: "r1", dataset: "pencil", dataset_id: "p", episode: 3, seconds: 9, source: "real", scene: "pencil", at_start: false, notes: ["no_objects"], ended: null, message: null } as const;
test("a loaded episode goes to its start, then plays", async () => {
  await show({ sim: true, replay: { ...loaded, notes: [...loaded.notes] } });
  expect(dock().getByText("Replay pencil, episode 4")).toBeTruthy();
  expect(dock().getByText(/Only the arm moves/)).toBeTruthy();
  expect(dock().queryByRole("button", { name: "Start teleop" })).toBeNull();
  await userEvent.click(button("Go to start"));
  expect(commands()).toEqual([{ type: "replay_home", args: { replay: "r1" } }]);
  await userEvent.click(button("Close replay"));
  expect(sent.map(({ path }) => path)).toContain("/api/replay/unload");
  become({ sim: true, replay: { ...loaded, notes: [], at_start: true } });
  expect(button("Start replay")).toBeTruthy();
});

test("the stage stays the same element from Operate to Record", async () => {
  await show();
  const main = screen.getByRole("region", { name: "Main view" });
  await act(async () => { location.hash = "#/record"; window.dispatchEvent(new HashChangeEvent("hashchange")); });
  expect(screen.getByRole("heading", { level: 1, name: "Record" })).toBeTruthy();
  expect(screen.getByRole("region", { name: "Main view" })).toBe(main);
});

test("a simulated arm without a leader arm says why teleop does not move it", async () => {
  config = { ...config, sim: true, teleop: { id: "mock_leader", port: "mock://leader" } };
  await show({ state: "TELEOP", sim: true });
  expect(await dock().findByText(/no leader arm/)).toBeTruthy();
  become({ state: "DISCONNECTED", sim: true });
  expect(dock().getByText(/no leader arm/)).toBeTruthy();
  config = { ...config, teleop: { id: "leader", port: "/dev/leader" } };
  resetConfig();
  become({ state: "IDLE", sim: true });
  become({ state: "TELEOP", sim: true });
  expect(dock().queryByText(/no leader arm/)).toBeNull();
});

test("where no picture can be made at all, the reason stands in its place", async () => {
  config = { ...config, preview_unavailable: "Camera pictures need OpenCV." };
  let watching = 0;
  vi.mocked(live.camera).mockImplementation(() => { watching++; return () => { watching--; }; });
  await show({ state: "IDLE", cameras: front });
  expect((await screen.findAllByText("Camera pictures need OpenCV.")).length).toBeGreaterThan(0);
  expect(watching).toBe(0); // asking for pictures would only fill the log of the agent
  // Without a first picture the agent calls the preview old: that is not the reason.
  become({ state: "IDLE", camera: { ...status().camera, preview_stale: true } });
  expect(screen.getAllByText("Camera pictures need OpenCV.").length).toBeGreaterThan(0);
  expect(screen.queryByText(/Waiting for a picture/)).toBeNull();
  // A second camera says the same.
  become({ state: "IDLE", cameras: { ...front, wrist: { ...Object.values(front)[0]!, primary: false } } as never });
  expect(screen.getAllByText("Camera pictures need OpenCV.").length).toBe(2);
  expect(watching).toBe(0);
});

test("whether the motors hold the arm is shown, also after an emergency stop", async () => {
  const motors = () => screen.queryByText("Motors")?.parentElement?.textContent;
  await show({ state: "IDLE", torque: true });
  expect(motors()).toBe("MotorsOn");
  act(() => usePanel.setState({ link: "lost" }));
  expect(motors()).toBeUndefined(); // they may have been switched off since
  expect(screen.queryByText("Control rate")).toBeNull();
  act(() => usePanel.setState({ link: "open" }));
  become({ state: "ESTOP", torque: false });
  expect(motors()).toBe("MotorsOff");
  become({ state: "IDLE", torque: null });
  expect(motors()).toBeUndefined();
  become({ state: "DISCONNECTED", torque: true });
  expect(motors()).toBeUndefined();
});

test("before a recording it is said that nothing moves the arm without a leader arm", async () => {
  config = { ...config, sim: true, teleop: { id: "mock_leader", port: "mock://leader" } };
  setForm({ dataset: "my-set", task: "Put it down" });
  location.hash = "#/record";
  await show({ state: "IDLE", sim: true });
  expect(await dock().findByText(/no leader arm/)).toBeTruthy();
  become({ state: "TELEOP", sim: true });
  expect(dock().getByText(/no leader arm/)).toBeTruthy();
  become({ state: "IDLE", mock: true }); // the leader of a practice arm moves by itself
  expect(dock().queryByText(/no leader arm/)).toBeNull();
});

test("the page opens while the settings are still those of the setup, which name no ports", async () => {
  config = { ...config, mode: "setup", robot: {}, teleop: {} };
  await show({ state: "DISCONNECTED", sim: true });
  expect(dock().getByRole("button", { name: "Connect" })).toBeTruthy();
});
test("an arm without calibration cannot be connected, and the way to calibrate it is there", async () => {
  config = { ...config, uncalibrated: ["leader"] };
  await show({ state: "DISCONNECTED" });
  become({ state: "DISCONNECTED" });
  expect(button("Connect").disabled).toBe(true);
  expect(dock().getByText("Calibrate the leader first.")).toBeTruthy();
  await userEvent.click(screen.getByRole("button", { name: "Calibrate" }));
  expect(location.hash).toBe("#/setup/leader");
  expect(commands()).toEqual([]);
});
test("the simulated arm needs no calibration", async () => {
  config = { ...config, uncalibrated: ["leader"] };
  await show({ state: "DISCONNECTED", sim: true });
  become({ state: "DISCONNECTED", sim: true });
  expect(button("Connect").disabled).toBe(false);
});

test("simulation: a newer version of the running scene is offered, and never started by itself", async () => {
  scenes = [...known, own("desk", "Tidy desk", { revision: "d2", made_by: "Claude" })];
  await show({ sim: true, sim_scene: "desk", sim_scene_revision: "d2", state: "TELEOP" });
  expect(screen.queryByText(/changed this scene/)).toBeNull();
  become({ sim: true, sim_scene: "desk", sim_scene_revision: "d1", state: "TELEOP" });
  expect(screen.getByText(/Claude changed this scene/)).toBeTruthy();
  expect(sent.filter(({ path }) => path === "/api/target")).toEqual([]);
  await userEvent.click(screen.getByRole("button", { name: "Use the new version" }));
  expect(sent.at(-1)).toEqual({ path: "/api/target", body: { to: "sim", leave: null, scene: "desk" } });
  become({ sim: true, sim_scene: "desk", sim_scene_revision: "d1", state: "DISCONNECTED" });
  expect(screen.queryByText(/changed this scene/)).toBeNull(); // the next Connect takes the newest
});
