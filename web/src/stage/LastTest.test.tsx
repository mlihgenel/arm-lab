import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test, vi } from "vitest";
import { resetJobs, useJobs } from "../state/jobs";
import { usePanel } from "../state/panel";
import { setPrefs } from "../state/prefs";
import { json, resetPanel, status } from "../test/panel";
import { A, B, round, scene, tried } from "../test/round";
import { LastTest } from "./LastTest";
import { loadRenderer } from "./loadRenderer";

vi.mock("./loadRenderer", () => ({ loadRenderer: vi.fn() }));
const setTries = vi.fn();
const ago = (hours: number) => new Date(Date.now() - hours * 3_600_000).toISOString();
const exam = (over = {}) => round({ id: "e1", by: "exam", target: "sim", scene, models: [A], closed_at: ago(1),
  tries: [tried(0, true, { start_at: [0.2, 0.1] }), tried(1, false, { start_at: [0.25, 0] }), tried(2, false, { start_at: [0.3, 0] }), tried(3, null, { start_at: [0.1, 0] }), tried(4, true)], ...over });
let rounds: ReturnType<typeof round>[];
const row = ({ id, by, target, closed_at, created_at, title, models }: ReturnType<typeof round>) => ({ id, by, target, closed_at, created_at, title, models: models.length, done: 4, total: 4 });
beforeEach(() => {
  localStorage.clear(); setPrefs({ marksOff: null }); resetJobs(); setTries.mockClear();
  resetPanel({ sim: true, sim_scene: "cube", sim_scene_id: scene.scene_id, sim_gripper_turn: scene.gripper_turn });
  rounds = [exam()];
  vi.mocked(loadRenderer).mockResolvedValue({ setTries } as never);
  vi.stubGlobal("fetch", vi.fn(async (path: string) => {
    if (path === "/api/evaluations") return json({ ok: true, broken: [], rounds: rounds.map(row) });
    const found = rounds.find(({ id }) => path === `/api/evaluations/${id}`);
    return found ? json({ ok: true, round: found, report: {} }) : json({ error: "no" }, 404);
  }));
});
const show = async () => { const view = render(<LastTest />); await act(async () => {}); await act(async () => {}); return view; };
const last = () => setTries.mock.calls.at(-1)?.[0];

test("the last test lies on the table, with how often it worked, until it is cleared", async () => {
  await show();
  expect(screen.getByRole("group", { name: "Last test, 3 places" }).textContent).toContain("1 worked");
  expect(screen.getByText("2 missed")).toBeTruthy();
  expect(last()).toEqual([{ at: [0.2, 0.1], worked: true }, { at: [0.25, 0], worked: false }, { at: [0.3, 0], worked: false }]);
  await userEvent.click(screen.getByRole("button", { name: "Clear the marks" }));
  expect(screen.queryByRole("group")).toBeNull();
  expect(last()).toEqual([]);
});
test.each([
  ["of another scene", { scene: { ...scene, name: "desk" } }], ["of yesterday and before", { closed_at: ago(25) }], ["of a person", { by: "person" as const }],
  ["of two models, whose marks would lie on each other", { models: [A, B] }], ["that goes on", { closed_at: null }], ["without places", { tries: [tried(0, true)] }],
])("a test %s is not shown", async (_, over) => {
  rounds = [exam(over)];
  await show();
  expect(screen.queryByRole("group")).toBeNull();
});
test.each([["another content", { sim_scene_id: "other" }], ["a gripper that is turned another way", { sim_gripper_turn: 90 }]])("a scene of the same name with %s takes the marks away at once", async (_, over) => {
  await show();
  expect(screen.getByRole("group")).toBeTruthy();
  act(() => usePanel.setState({ status: status({ sim: true, sim_scene: "cube", sim_scene_id: scene.scene_id, sim_gripper_turn: scene.gripper_turn, ...over }) }));
  expect(screen.queryByRole("group")).toBeNull();
  expect(last()).toEqual([]);
});
test("the marks go when the test gets old, also when nothing else happens", async () => {
  rounds = [exam({ closed_at: ago(23.5) })];
  vi.useFakeTimers({ now: Date.now(), toFake: ["Date", "setTimeout", "clearTimeout"] });
  try {
    await show();
    expect(screen.getByRole("group")).toBeTruthy();
    await act(async () => { vi.advanceTimersByTime(3_600_000); });
    expect(screen.queryByRole("group")).toBeNull();
  } finally { vi.useRealTimers(); }
});
test("a real arm has no marks", async () => {
  usePanel.setState({ status: status({ sim: false, sim_scene: null }) });
  await show();
  expect(screen.queryByRole("group")).toBeNull();
});
test("a test that ends meanwhile is shown, also after the one before was cleared", async () => {
  await show();
  await userEvent.click(screen.getByRole("button", { name: "Clear the marks" }));
  const job = { id: "j", kind: "sim_exam", dataset: null, progress: null, phase: null, message: null };
  await act(async () => useJobs.setState({ jobs: [{ ...job, state: "running" }] }));
  rounds = [exam({ id: "e2", closed_at: ago(0) }), ...rounds];
  await act(async () => useJobs.setState({ jobs: [{ ...job, state: "done" }] }));
  await act(async () => {});
  expect(screen.getByRole("group", { name: "Last test, 3 places" })).toBeTruthy();
});
test("away from the page the table is empty again", async () => {
  const { unmount } = await show();
  unmount();
  expect(last()).toEqual([]);
});
