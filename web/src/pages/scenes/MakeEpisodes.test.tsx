import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test, vi } from "vitest";
import { App } from "../../App";
import { live } from "../../api/live";
import { resetConfig } from "../../state/config";
import { resetRecording } from "../../state/recording";
import { resetScenes, type SceneRow } from "../../state/scenes";
import { text } from "../../text/en";
import { json, resetPanel, robot, screenWidth, status } from "../../test/panel";

vi.mock("../../stage/loadRenderer", () => ({ loadRenderer: async () => null }));
const words = text.scenes.make;
const cube: SceneRow = { name: "cube", title: "", task: "Put the cube in the bin", builtin: true, revision: "c", problem: null, modified: null, made_by: null, check: null };
const desk: SceneRow = { ...cube, name: "desk", title: "Tidy desk", task: "Clear the desk", builtin: false, revision: "d1", modified: 1_766_570_000 };
const far = { code: "reach", object: "block", message: "The arm does not get to it.", blocking: true };
let rows: SceneRow[];
let posted: { path: string; body: unknown }[];
let answer: () => Response;

beforeEach(() => {
  localStorage.clear();
  screenWidth(1366);
  location.hash = "#/scenes";
  rows = [cube, desk]; posted = [];
  answer = () => json({ ok: true, id: "j1" }, 202);
  resetConfig(); resetScenes(); resetRecording();
  vi.spyOn(live, "camera").mockReturnValue(() => {});
  vi.spyOn(live, "joints").mockReturnValue(() => {});
  vi.stubGlobal("fetch", vi.fn(async (path: string, init?: RequestInit) => {
    if (init?.method === "POST") posted.push({ path, body: init.body ? JSON.parse(String(init.body)) : null });
    if (path === "/api/sim/episodes") return answer();
    if (path === "/api/robot") return json(robot);
    if (path === "/api/scenes") return json({ scenes: rows });
    if (path === "/api/jobs") return json({ jobs: [] });
    if (path === "/api/datasets") return json({ datasets: [{ name: "desk-sim", dataset_id: "1", sim_scene: "desk", root_kind: "write" }, { name: "desk-sim-2", dataset_id: "2", sim_scene: "desk", root_kind: "read" }] });
    return json({ ok: true });
  }));
});
async function show(over: Parameters<typeof status>[0] = {}) {
  resetPanel({ state: "DISCONNECTED", sim: true, sim_scene: "cube", ...over });
  render(<App />);
  await act(async () => {});
}
const make = (scene: string) => within(screen.getByRole("article", { name: scene })).getByRole("button", { name: words.open }) as HTMLButtonElement;
async function open(scene: string, over = {}) {
  await show(over);
  await userEvent.click(make(scene));
  return within(await screen.findByRole("dialog"));
}

test("episodes are made with the values of the dialog, and Activity shows them", async () => {
  const dialog = await open("Tidy desk");
  const name = dialog.getByLabelText(words.name) as HTMLInputElement;
  expect(name.value).toBe("desk-sim-2"); // desk-sim is there already
  await userEvent.clear(name);
  await userEvent.type(name, "tidy");
  await userEvent.clear(dialog.getByLabelText(words.count));
  await userEvent.type(dialog.getByLabelText(words.count), "120");
  await userEvent.click(dialog.getByRole("radio", { name: words.variations.place }));
  await userEvent.click(dialog.getByRole("button", { name: words.start }));
  expect(posted.find(({ path }) => path === "/api/sim/episodes")!.body).toEqual({ name: "tidy", scene: "desk", episodes: 120, variation: "place" });
  await waitFor(() => expect(location.hash).toBe("#/activity"));
});

test("a built-in scene has it too", async () => {
  const dialog = await open("Cube");
  expect((dialog.getByLabelText(words.name) as HTMLInputElement).value).toBe("cube-sim");
  expect((dialog.getByLabelText(words.count) as HTMLInputElement).value).toBe("50");
});

test("a name that is taken or not possible is said before it is sent", async () => {
  const dialog = await open("Tidy desk");
  const name = dialog.getByLabelText(words.name);
  await userEvent.clear(name);
  await userEvent.type(name, "desk-sim");
  expect(dialog.getAllByText(words.taken).length).toBeGreaterThan(0);
  expect((dialog.getByRole("button", { name: words.start }) as HTMLButtonElement).disabled).toBe(true);
  await userEvent.clear(name);
  await userEvent.type(name, "Tidy desk");
  expect(dialog.getAllByText(words.letters).length).toBeGreaterThan(0);
});

test("a refusal stays in the dialog with what was typed", async () => {
  answer = () => json({ ok: false, error: "finish the recording first" }, 409);
  const dialog = await open("Tidy desk");
  await userEvent.click(dialog.getByRole("button", { name: words.start }));
  expect(await dialog.findByText("finish the recording first")).toBeTruthy();
  expect(location.hash).toBe("#/scenes");
  expect((dialog.getByLabelText(words.name) as HTMLInputElement).value).toBe("desk-sim-2");
});

test("with a connected arm it says that the job waits", async () => {
  expect((await open("Tidy desk", { state: "IDLE" })).getByText(words.waits)).toBeTruthy();
});
test("without one it does not", async () => {
  expect((await open("Tidy desk")).queryByText(words.waits)).toBeNull();
});

test("a scene that fails its check makes no episodes, and the reason is there", async () => {
  rows = [cube, { ...desk, check: { ok: false, problems: [far] } }];
  await show();
  expect(make("Tidy desk").disabled).toBe(true);
  expect(within(screen.getByRole("article", { name: "Tidy desk" })).getByText(words.fails)).toBeTruthy();
});

test("without control nothing is made", async () => {
  await show({ operator: false });
  expect(make("Tidy desk").disabled).toBe(true);
});
