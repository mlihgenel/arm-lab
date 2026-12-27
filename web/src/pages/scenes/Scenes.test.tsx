import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test, vi } from "vitest";
import { App } from "../../App";
import { live } from "../../api/live";
import { resetConfig } from "../../state/config";
import { resetRecording } from "../../state/recording";
import { usePanel } from "../../state/panel";
import { draftKey, hasDraft, resetScenes, type SceneRow } from "../../state/scenes";
import { text } from "../../text/en";
import { ack, json, resetPanel, robot, screenWidth, status } from "../../test/panel";

vi.mock("../../stage/loadRenderer", () => ({ loadRenderer: async () => null }));
const far = { code: "reach", object: "block", message: "The arm does not get to it.", blocking: true };
const slow = { code: "speed", object: null, message: "This computer is too slow.", blocking: false };
const cube: SceneRow = { name: "cube", title: "Cube in the bin", task: "Put the cube in the bin", builtin: true, revision: "c", problem: null, modified: null, made_by: null, check: null };
const desk: SceneRow = { ...cube, name: "desk", title: "Tidy desk", task: "Clear the desk", builtin: false, revision: "d1", modified: 1_766_570_000 };
const broken: SceneRow = { ...desk, name: "broken", title: "", task: "", revision: null, problem: "line 3: objects is missing" };
let rows: SceneRow[];
let posted: { path: string; body: unknown }[];
let replies: Record<string, () => Response | Promise<Response>>;

beforeEach(() => {
  localStorage.clear();
  screenWidth(1366);
  location.hash = "#/scenes";
  rows = [cube, desk]; posted = []; replies = {};
  resetConfig(); resetScenes(); resetRecording();
  vi.spyOn(live, "camera").mockReturnValue(() => {});
  vi.spyOn(live, "joints").mockReturnValue(() => {});
  vi.stubGlobal("fetch", vi.fn(async (path: string, init?: RequestInit) => {
    if (init?.method === "POST") posted.push({ path, body: init.body ? JSON.parse(String(init.body)) : null });
    if (replies[path]) return replies[path]();
    if (path === "/api/robot") return json(robot);
    if (path === "/api/scenes") return json({ scenes: rows });
    if (path === "/api/scenes/desk") return json({ name: "desk", builtin: false, revision: "d1", scene: { title: "Tidy desk" } });
    if (path === "/api/datasets") return json({ datasets: [{ name: "a", dataset_id: "1", sim_scene: "desk" }, { name: "b", dataset_id: "2", sim_scene: "desk" }, { name: "c", dataset_id: "3", sim_scene: "cube" }] });
    return path === "/api/cmd" ? ack("x") : json({ ok: true });
  }));
});
async function show(over: Parameters<typeof status>[0] = {}) {
  resetPanel({ state: "DISCONNECTED", sim: true, sim_scene: "cube", ...over });
  render(<App />);
  await act(async () => {});
}
const card = (name: string) => within(screen.getByRole("article", { name }));
const button = (scene: string, name: string) => card(scene).getByRole("button", { name }) as HTMLButtonElement;

test("each scene has its task, how often it was recorded, and what can be done with it", async () => {
  await show();
  expect(card("Tidy desk").getByText("Clear the desk")).toBeTruthy();
  expect(card("Tidy desk").getByText(/2 datasets/)).toBeTruthy();
  expect(card("Tidy desk").getByText("Not checked")).toBeTruthy();
  expect(card("Cube").getByText("In use")).toBeTruthy();
  expect(card("Cube").getByText(/Built in/)).toBeTruthy();
  expect(card("Cube").queryByRole("button", { name: "Move to trash" })).toBeNull();
  expect(card("Cube").queryByRole("button", { name: "Check" })).toBeNull(); // it is known to work
});

test("the list is there with a real arm too, but a scene cannot be used then", async () => {
  await show({ sim: false, sim_scene: null });
  expect(button("Tidy desk", "Use").disabled).toBe(true);
  expect(card("Tidy desk").getByText(/simulated arm/)).toBeTruthy();
});

test("Use chooses the scene and goes to Operate", async () => {
  await show();
  await userEvent.click(button("Tidy desk", "Use"));
  expect(posted.find(({ path }) => path === "/api/cmd")!.body).toMatchObject({ type: "sim_scene", args: { scene: "desk" } });
  await waitFor(() => expect(location.hash).toBe("#/operate"));
});

test("the scene in use is opened without choosing it again", async () => {
  await show({ state: "IDLE" });
  await userEvent.click(button("Cube", "Open in Operate"));
  await waitFor(() => expect(location.hash).toBe("#/operate"));
  expect(posted).toEqual([]);
});

test("a refused choice stays on this page", async () => {
  replies["/api/cmd"] = () => json({ type: "error", code: "range", message: "Not now." });
  await show();
  await userEvent.click(button("Tidy desk", "Use"));
  expect(await screen.findByText("Not now.")).toBeTruthy();
  expect(location.hash).toBe("#/scenes");
});

test("a connected arm gets the scene without being disconnected by hand", async () => {
  await show({ state: "IDLE" });
  await userEvent.click(button("Tidy desk", "Use"));
  expect(posted.at(-1)).toEqual({ path: "/api/target", body: { to: "sim", leave: null, scene: "desk" } });
  await waitFor(() => expect(location.hash).toBe("#/operate"));
});

test("a connected arm that does not get the scene keeps the person here, with the reason", async () => {
  replies["/api/target"] = () => json({ ok: false, code: "scene", error: "This scene cannot be used." }, 409);
  await show({ state: "TELEOP" });
  await userEvent.click(button("Tidy desk", "Use"));
  expect(await screen.findByText("This scene cannot be used.")).toBeTruthy();
  expect(location.hash).toBe("#/scenes");
});

test.each(["RECORDING", "POLICY", "REPLAY", "ESTOP"] as const)("in %s the scene cannot be changed, and the reason is there", async (state) => {
  await show({ state });
  expect(button("Tidy desk", "Use").disabled).toBe(true);
  expect(card("Tidy desk").getByText(text.why.states[state]!)).toBeTruthy();
});

test("a check says what is wrong with which object", async () => {
  const other = { ...desk, name: "other", title: "Other" };
  rows = [cube, desk, other];
  await show();
  let answer: (reply: Response) => void = () => {};
  replies["/api/scenes/check"] = () => new Promise((done) => { answer = done; });
  await userEvent.click(button("Tidy desk", "Check"));
  expect(posted.at(-1)).toEqual({ path: "/api/scenes/check", body: { scene: { title: "Tidy desk" } } });
  expect(button("Tidy desk", "Check").disabled).toBe(true);
  expect(button("Other", "Check").disabled).toBe(true); // one at a time: a new one would end it
  rows = [cube, { ...desk, check: { ok: false, problems: [far, slow] } }];
  await act(async () => answer(json({ ok: true, report: {} })));
  expect(card("Tidy desk").getByText("Does not pass its check")).toBeTruthy();
  expect(card("Tidy desk").getByText("block: The arm does not get to it.")).toBeTruthy();
  expect(card("Tidy desk").getByText("This computer is too slow.")).toBeTruthy();
  expect(button("Tidy desk", "Check").disabled).toBe(false);
});

test("a check that cannot be made says why", async () => {
  replies["/api/scenes/check"] = () => json({ ok: false, error: "Checking a scene needs MuJoCo." }, 503);
  await show();
  await userEvent.click(button("Tidy desk", "Check"));
  expect(await screen.findByText("Checking a scene needs MuJoCo.")).toBeTruthy();
  expect(button("Tidy desk", "Check").disabled).toBe(false);
});

test("a copy appears in the list", async () => {
  await show();
  replies["/api/scenes/cube/copy"] = () => { rows = [...rows, { ...desk, name: "cube-copy", title: "Cube in the bin copy" }]; return json({ ok: true, name: "cube-copy" }); };
  await userEvent.click(button("Cube", "Duplicate"));
  expect(await screen.findByRole("article", { name: "Cube in the bin copy" })).toBeTruthy();
});

test("the trash asks first, and says that datasets keep their scene", async () => {
  localStorage.setItem(draftKey("desk"), "{}");
  await show();
  await userEvent.click(button("Tidy desk", "Move to trash"));
  const dialog = within(screen.getByRole("dialog"));
  expect(dialog.getByText(/datasets keep/i)).toBeTruthy();
  expect(posted).toEqual([]);
  rows = [cube];
  await userEvent.click(dialog.getByRole("button", { name: "Move to trash" }));
  expect(posted.at(-1)!.path).toBe("/api/scenes/desk/trash");
  expect(hasDraft("desk")).toBe(false); // a new scene of that name does not find it
  await waitFor(() => expect(screen.queryByRole("article", { name: "Tidy desk" })).toBeNull());
  expect(screen.queryByRole("dialog")).toBeNull();
});

test("a broken file has its reason, and only the trash", async () => {
  rows = [cube, broken];
  await show();
  expect(card("broken").getByText(/line 3: objects is missing/)).toBeTruthy();
  expect(card("broken").getAllByRole("button").map((one) => one.getAttribute("aria-label") ?? one.textContent)).toEqual(["Move to trash"]);
});

test("without control nothing can be changed", async () => {
  await show({ operator: false });
  for (const name of ["Use", "Check", "Duplicate", "Move to trash"]) expect(button("Tidy desk", name).disabled).toBe(true);
  expect(card("Tidy desk").getAllByText(/Take control/).length).toBeGreaterThan(0);
});

test("when the list cannot be read there is a way to try again", async () => {
  replies["/api/scenes"] = () => json({ error: "The disk is gone." }, 500);
  await show();
  expect(screen.getByText("The disk is gone.")).toBeTruthy();
  delete replies["/api/scenes"];
  await userEvent.click(screen.getByRole("button", { name: "Try again" }));
  expect(await screen.findByRole("article", { name: "Tidy desk" })).toBeTruthy();
});

const onDesk = { state: "IDLE", sim: true, sim_scene: "desk", sim_scene_revision: "d1", host: { disk_free_gb: 50 } } as const;
const start = () => screen.getByRole("button", { name: "Start recording" }) as HTMLButtonElement;
const checks = () => posted.filter(({ path }) => path === "/api/scenes/check").length;

test("Record does not start in a scene that fails its check, and leads to it", async () => {
  location.hash = "#/record";
  rows = [cube, { ...desk, check: { ok: false, problems: [slow, far] } }];
  await show(onDesk);
  await userEvent.type(screen.getByLabelText("Task"), "Clear it");
  expect(start().disabled).toBe(true);
  expect(screen.getByText("Does not pass its check.")).toBeTruthy();
  expect(screen.getByText("block: The arm does not get to it.")).toBeTruthy();
  await userEvent.click(screen.getByRole("button", { name: "Open scene" }));
  expect(location.hash).toBe("#/scenes/desk");
  expect(checks()).toBe(0);
});

test("Record checks a scene once that nobody has checked", async () => {
  location.hash = "#/record";
  replies["/api/scenes/check"] = () => { rows = [cube, { ...desk, check: { ok: false, problems: [far] } }]; return json({ ok: true, report: {} }); };
  await show(onDesk);
  await waitFor(() => expect(checks()).toBe(1));
  expect(await screen.findByText("block: The arm does not get to it.")).toBeTruthy();
});

test("a check that failed is not tried again each time Record is opened", async () => {
  location.hash = "#/record";
  replies["/api/scenes/check"] = () => json({ ok: false, error: "no" }, 409);
  await show(onDesk);
  await waitFor(() => expect(checks()).toBe(1));
  for (const page of ["#/scenes", "#/record"]) {
    await act(async () => { location.hash = page; window.dispatchEvent(new HashChangeEvent("hashchange")); });
  }
  expect(start()).toBeTruthy();
  expect(checks()).toBe(1);
});

test("a check of another version than the simulated one does not count in Record", async () => {
  location.hash = "#/record";
  rows = [cube, { ...desk, revision: "d2", check: { ok: false, problems: [far] } }];
  await show(onDesk);
  expect(screen.queryByText("block: The arm does not get to it.")).toBeNull();
  expect(checks()).toBe(0);
});

test("Record says nothing about a built-in scene or a check that only warns", async () => {
  location.hash = "#/record";
  rows = [cube, { ...desk, check: { ok: true, problems: [slow] } }];
  await show(onDesk);
  expect(screen.queryByRole("button", { name: "Open scene" })).toBeNull();
  await act(async () => resetPanel({ ...onDesk, sim_scene: "cube", sim_scene_revision: null }));
  expect(checks()).toBe(0);
});

test("Record does not have a scene checked while it records, but afterwards", async () => {
  location.hash = "#/record";
  await show({ ...onDesk, state: "RECORDING" });
  expect(checks()).toBe(0);
  await act(async () => resetPanel({ ...onDesk }));
  await waitFor(() => expect(checks()).toBe(1));
});

test("Record waits for a check that runs already, then has its own scene checked", async () => {
  rows = [cube, desk, { ...desk, name: "other", title: "Other", revision: "o1" }];
  replies["/api/scenes/other"] = () => json({ scene: { title: "Other" } });
  let answer: (reply: Response) => void = () => {};
  replies["/api/scenes/check"] = () => new Promise((done) => { answer = done; });
  await show(onDesk);
  await userEvent.click(button("Other", "Check"));
  await act(async () => { location.hash = "#/record"; window.dispatchEvent(new HashChangeEvent("hashchange")); });
  expect(start()).toBeTruthy();
  expect(checks()).toBe(1);
  await act(async () => answer(json({ ok: true, report: {} })));
  await waitFor(() => expect(checks()).toBe(2));
  expect(posted.filter(({ path }) => path === "/api/scenes/check")[1]!.body).toEqual({ scene: { title: "Tidy desk" } });
});

test("without the agent the reason is the connection, not the arm", async () => {
  await show({ state: "IDLE" });
  await act(async () => usePanel.setState({ link: "lost" }));
  expect(card("Tidy desk").getAllByText(text.why.link).length).toBe(5);
});

test("nothing is thrown away after control went to another tab", async () => {
  await show();
  await userEvent.click(button("Tidy desk", "Move to trash"));
  await act(async () => resetPanel({ state: "DISCONNECTED", sim: true, sim_scene: "cube", operator: false }));
  const dialog = within(screen.getByRole("dialog"));
  expect((dialog.getByRole("button", { name: "Move to trash" }) as HTMLButtonElement).disabled).toBe(true);
  expect(dialog.getByText(/Take control/)).toBeTruthy();
});

test("a scene that an AI app made says so, and comes without loading the page again", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    await show();
    expect(screen.queryByText(/Made by/)).toBeNull();
    rows = [cube, desk, { ...desk, name: "tray", title: "Cube to the tray", made_by: "Claude" }];
    await act(async () => { await vi.advanceTimersByTimeAsync(5100); });
    expect(card("Cube to the tray").getByText(/Made by Claude/)).toBeTruthy();
    expect(card("Tidy desk").queryByText(/Made by/)).toBeNull();
  } finally { vi.useRealTimers(); }
});
