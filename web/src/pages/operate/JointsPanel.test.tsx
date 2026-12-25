import { act, render, screen, waitFor, within } from "@testing-library/react";
import { expect, test, vi } from "vitest";
import { live, type Joints } from "../../api/live";
import type { RobotJoint } from "../../api/types.gen";
import { usePanel } from "../../state/panel";
import { json, resetPanel, robot } from "../../test/panel";
import { JointsPanel } from "./JointsPanel";

const made = (name: string, title: string, group: RobotJoint["group"], unit: RobotJoint["unit"]): RobotJoint => ({ name, title, group, unit });
const seven = [
  made("a", "Base turn", "arm", "deg"), made("b", "Shoulder", "arm", "deg"), made("c", "Elbow", "arm", "deg"), made("d", "Forearm", "arm", "deg"),
  made("e", "Wrist", "arm", "deg"), made("f", "Hand", "gripper", "percent"), made("g", "Drive", "base", "m_s"),
];

test("a robot with seven joints gets seven bars, each in its own unit", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => json({ ...robot, joints: seven })));
  const listeners = new Set<(joints: Joints) => void>();
  vi.spyOn(live, "joints").mockImplementation((tell) => { listeners.add(tell); return () => { listeners.delete(tell); }; });
  resetPanel({ state: "TELEOP", rest: { available: true, valid: true, positions: {} } });
  render(<JointsPanel />);
  expect((await screen.findAllByRole("rowheader")).map((cell) => cell.textContent)).toEqual(seven.map(({ title }) => title));
  await waitFor(() => expect(listeners.size).toBe(seven.length)); // the rows are there a moment before they listen
  act(() => listeners.forEach((tell) => tell({ follower: { a: 90, f: 25, g: -0.5 }, leader: { g: 0.5 } } as unknown as Joints)));
  const bar = (title: string) => {
    const row = screen.getByRole("rowheader", { name: title }).parentElement!;
    const { left, width } = row.querySelector<HTMLElement>("[data-part=fill]")!.style;
    return [within(row).getAllByRole("cell")[0]!.textContent, left, width];
  };
  expect(bar("Base turn")).toEqual(["90.0", "50%", "25%"]);
  expect(bar("Hand")).toEqual(["25.0", "0%", "25%"]);
  expect(bar("Drive")).toEqual(["-0.5", "25%", "25%"]); // backwards: to the left of the middle
  expect(bar("Elbow")[0]).toBe("–"); // nothing is known of it
});

test("how far the arm is from what is asked is shown, and marked when it is far", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => json({ ...robot, joints: seven })));
  const listeners = new Set<(joints: Joints) => void>();
  vi.spyOn(live, "joints").mockImplementation((tell) => { listeners.add(tell); return () => { listeners.delete(tell); }; });
  resetPanel({ state: "TELEOP" });
  render(<JointsPanel />);
  await waitFor(() => expect(listeners.size).toBe(seven.length));
  const tell = (follower: object, leader: object) => act(() => listeners.forEach((each) => each({ follower, leader } as unknown as Joints)));
  const apart = (title: string) => {
    const cell = screen.getByRole("rowheader", { name: title }).parentElement!.querySelector<HTMLElement>("[data-part=apart]")!;
    return [cell.textContent, cell.dataset.far !== undefined];
  };
  tell({ a: 10, b: 20, c: 1, f: 40, g: 0 }, { a: 5, b: 24.9, f: 46, g: 9 });
  expect(apart("Base turn")).toEqual(["+5.0", true]);
  expect(apart("Shoulder")).toEqual(["−4.9", false]);
  expect(apart("Elbow")).toEqual(["–", false]); // nothing is asked of it
  expect(apart("Hand")).toEqual(["−6.0", true]);
  expect(apart("Drive")).toEqual(["−9.0", false]); // a speed: no angle to be off by
  tell({ a: 5 }, { a: 5 });
  expect(apart("Base turn")).toEqual(["0.0", false]);
  tell({ a: 10 }, { a: 5 });
  const [heads, first] = screen.getAllByRole("row");
  expect(within(first!).getAllByRole("cell")).toHaveLength(within(heads!).getAllByRole("columnheader").length - 1); // the bar is a drawing
  act(() => usePanel.setState({ link: "lost" }));
  expect(apart("Base turn")).toEqual(["–", false]); // nobody knows where the arm is now
});
