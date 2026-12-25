import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { live, type Joints } from "../../api/live";
import { resetConfig } from "../../state/config";
import { usePanel } from "../../state/panel";
import { json, resetPanel, robot, status } from "../../test/panel";
import { Actions } from "./Dock";
import { SceneControls } from "./SceneControls";

let posted: unknown[];
let listeners: Set<(joints: Joints) => void>;
const teleop = { sim: true, state: "TELEOP", sim_scene: "pencil", job: { phase: "follow" } } as const;
const bend = robot.joints.find(({ group }) => group === "arm")!.name;
const jaw = robot.joints.find(({ group }) => group === "gripper")!.name;
const tell = (joint: string, arm: number, leader: number) => act(() => listeners.forEach((each) => each({ follower: { [joint]: arm }, leader: { [joint]: leader } } as unknown as Joints)));
const wait = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });
const stuck = () => screen.queryByText(/^The arm is stuck/);

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  posted = []; listeners = new Set(); resetConfig();
  vi.spyOn(live, "joints").mockImplementation((each) => { listeners.add(each); return () => { listeners.delete(each); }; });
  vi.stubGlobal("fetch", vi.fn(async (path: string, init?: RequestInit) => {
    if (path === "/api/robot") return json(robot);
    if (path === "/api/target") posted.push(JSON.parse(String(init!.body)));
    return json({ ok: true });
  }));
});
afterEach(() => { vi.useRealTimers(); });
async function show(over: Parameters<typeof status>[0] = teleop) {
  resetPanel(over);
  render(<Actions settled />);
  await wait(10);
}

test("a simulated arm that stays far from its leader is stuck, and can be put back", async () => {
  await show();
  tell(bend, 45, -100);
  await wait(1500);
  expect(stuck()).toBeNull(); // it may still be on its way
  await wait(1000);
  expect(stuck()).toBeTruthy();
  await userEvent.setup({ advanceTimers: vi.advanceTimersByTime }).click(screen.getByRole("button", { name: "Put the arm back" }));
  expect(posted).toEqual([{ to: "sim", leave: null, scene: "pencil" }]);
  tell(bend, -98, -100);
  expect(stuck()).toBeNull();
});
test("an arm that catches up in between is not stuck", async () => {
  await show();
  for (let i = 0; i < 4; i++) { tell(bend, 45, 0); await wait(1500); expect(stuck()).toBeNull(); tell(bend, 1, 0); await wait(100); }
});
test("a gripper that holds something is not stuck", async () => {
  await show();
  tell(jaw, 60, 0);
  await wait(5000);
  expect(stuck()).toBeNull();
});
test("only a simulated arm that follows can be stuck", async () => {
  await show({ ...teleop, sim: false });
  tell(bend, 45, -100);
  await wait(5000);
  expect(stuck()).toBeNull();
  act(() => usePanel.setState({ status: status({ ...teleop, state: "IDLE" }) }));
  tell(bend, 45, -100);
  await wait(5000);
  expect(stuck()).toBeNull();
});
test("the simulation can be started over at any time", async () => {
  resetPanel({ ...teleop, state: "IDLE" });
  render(<SceneControls />);
  await wait(10);
  await userEvent.setup({ advanceTimers: vi.advanceTimersByTime }).click(screen.getByRole("button", { name: "Put the arm back" }));
  expect(posted).toEqual([{ to: "sim", leave: null, scene: "pencil" }]);
  act(() => usePanel.setState({ status: status({ ...teleop, state: "RECORDING" }) }));
  expect(screen.getByRole("button", { name: "Put the arm back" }).getAttribute("aria-disabled") ?? String((screen.getByRole("button", { name: "Put the arm back" }) as HTMLButtonElement).disabled)).toBe("true");
});

test("a tab that only watches is told of a stuck arm, but cannot put it back", async () => {
  await show({ ...teleop, operator: false });
  tell(bend, 45, -100);
  await wait(2500);
  expect(stuck()).toBeTruthy();
  expect((screen.getByRole("button", { name: "Put the arm back" }) as HTMLButtonElement).disabled).toBe(true);
});

test("when the link is lost nobody knows whether the arm is stuck", async () => {
  await show();
  tell(bend, 45, -100);
  await wait(500);
  act(() => usePanel.setState({ link: "lost" }));
  await wait(3000);
  expect(stuck()).toBeNull();
  expect(screen.queryByRole("button", { name: "Put the arm back" })).toBeNull();
});
