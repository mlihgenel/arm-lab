import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, test, vi } from "vitest";
import { live, type Joints } from "../../api/live";
import { resetByHand } from "../../state/byHand";
import { resetConfig } from "../../state/config";
import { receive } from "../../state/panel";
import { ack, json, resetPanel, robot, status } from "../../test/panel";
import { useSpaceIsEstop } from "../../shell/EstopButton";
import { Actions } from "./Dock";
import { JointsPanel } from "./JointsPanel";

const movable = { pan: [-90, 90], jaw: [0, 100] } as Record<string, number[]>;
const sim = { sim: true, state: "IDLE", movable } as Parameters<typeof status>[0];
let listeners: Set<(joints: Joints) => void>, sent: string[], paths: string[];
const tell = (follower: object) => act(() => listeners.forEach((each) => each({ follower, leader: {} } as unknown as Joints)));
const slider = (name = "Shoulder pan") => screen.getByRole<HTMLInputElement>("slider", { name });
/** The rows are there a moment before they listen: each row and its slider. */
const shown = () => waitFor(() => expect(listeners.size).toBe(2 * screen.getAllByRole("slider").length));
beforeEach(() => {
  listeners = new Set(); sent = []; paths = []; resetConfig(); resetByHand(); resetPanel(sim);
  vi.spyOn(live, "joints").mockImplementation((each) => { listeners.add(each); return () => { listeners.delete(each); }; });
  vi.stubGlobal("fetch", vi.fn(async (path: string, init?: RequestInit) => {
    paths.push(path);
    if (path === "/api/robot") return json(robot);
    if (path === "/api/config") return json({ generation: 1, teleop: { port: "mock://leader" } });
    if (path === "/api/cmd") sent.push(JSON.stringify(JSON.parse(String(init!.body)).args.joints));
    return ack("x");
  }));
});

test("each joint of a simulated arm has a slider with the reach that the agent tells", async () => {
  render(<JointsPanel />);
  await shown();
  expect([slider().min, slider().max, slider("Gripper").min, slider("Gripper").max]).toEqual(["-90", "90", "0", "100"]);
  tell({ pan: 30.4, jaw: 55 });
  expect([slider().value, slider().getAttribute("aria-valuetext")]).toEqual(["30.4", "30°"]);
  expect(slider("Gripper").getAttribute("aria-valuetext")).toBe("55 %");
  fireEvent.pointerDown(slider());
  fireEvent.change(slider(), { target: { value: "42" } });
  tell({ pan: 33, jaw: 55 }); // on its way: the slider stays under the finger
  expect([sent, slider().value]).toEqual([['{"pan":42}'], "42"]);
});
test("while the sliders move the arm it is not compared with a leader that it does not follow", async () => {
  render(<JointsPanel />);
  await shown();
  act(() => listeners.forEach((each) => each({ follower: { pan: 45, jaw: 5 }, leader: { pan: 0, jaw: 5 } } as unknown as Joints)));
  const cells = () => [...slider().parentElement!.querySelectorAll("[role=cell]")].map(({ textContent }) => textContent);
  expect(cells()).toEqual(["45.0", "–", "–"]);
});
test("a stop puts the slider back to where the arm is", async () => {
  render(<JointsPanel />);
  await shown();
  tell({ pan: 10, jaw: 50 });
  fireEvent.pointerDown(slider());
  fireEvent.change(slider(), { target: { value: "80" } });
  tell({ pan: 25, jaw: 50 });
  act(() => receive(status({ ...sim, stops: 1 })));
  fireEvent.change(slider(), { target: { value: "85" } });
  fireEvent.pointerUp(slider());
  expect([sent, slider().value]).toEqual([['{"pan":80}'], "25"]);
});
test("a second finger on Stop takes the focus, and the first one still moves nothing more", async () => {
  render(<JointsPanel />);
  await shown();
  tell({ pan: 10, jaw: 50 });
  fireEvent.pointerDown(slider());
  fireEvent.change(slider(), { target: { value: "80" } });
  act(() => receive(status({ ...sim, stops: 1 })));
  fireEvent.blur(slider());
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 100)); }); // the way is free for another place
  fireEvent.change(slider(), { target: { value: "85" } });
  expect(sent).toEqual(['{"pan":80}']);
  fireEvent.pointerUp(slider());
  fireEvent.pointerDown(slider()); // a new press is a new wish
  fireEvent.change(slider(), { target: { value: "20" } });
  expect(sent).toEqual(['{"pan":80}', '{"pan":20}']);
});
test.each([
  ["a real arm", { state: "IDLE" }], ["teleop", { ...sim, state: "TELEOP" }], ["the way to the rest pose", { ...sim, state: "PARKING", job: { phase: "parking" } }],
  ["an emergency stop", { ...sim, state: "ESTOP" }], ["a connection to come", { ...sim, state: "DISCONNECTED", movable: {} }],
] as [string, Parameters<typeof status>[0]][])("%s has no sliders", async (_name, over) => {
  resetPanel(over);
  render(<JointsPanel />);
  expect(await screen.findByRole("rowheader", { name: "Gripper" })).toBeTruthy();
  expect(screen.queryByRole("slider")).toBeNull();
});
test("without control the sliders are closed", async () => {
  resetPanel({ ...sim, operator: false });
  render(<JointsPanel />);
  expect((await screen.findAllByRole<HTMLInputElement>("slider")).every(({ disabled }) => disabled)).toBe(true);
});
test("Space on a slider is the emergency stop", async () => {
  const Page = () => { useSpaceIsEstop(); return <JointsPanel />; };
  render(<Page />);
  await shown();
  fireEvent.keyDown(slider(), { code: "Space", key: " " });
  expect(paths).toContain("/api/estop");
});
test("other keys do not give a held arrow key back its move after a stop", async () => {
  const Page = () => { useSpaceIsEstop(); return <JointsPanel />; };
  render(<Page />);
  await shown();
  tell({ pan: 10, jaw: 50 });
  fireEvent.keyDown(slider(), { code: "ArrowRight", key: "ArrowRight" });
  fireEvent.change(slider(), { target: { value: "12" } });
  act(() => receive(status({ ...sim, stops: 1 })));
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 100)); });
  for (const key of ["Shift", "Escape", " "]) {
    const code = key === " " ? "Space" : key;
    fireEvent.keyDown(slider(), { code, key }); fireEvent.keyUp(slider(), { code, key });
  }
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 20)); }); // the E-STOP was answered
  fireEvent.keyDown(slider(), { code: "ArrowRight", key: "ArrowRight", repeat: true });
  fireEvent.change(slider(), { target: { value: "14" } });
  expect(sent).toEqual(['{"pan":12}']);
  fireEvent.keyUp(slider(), { code: "ArrowRight", key: "ArrowRight" });
  fireEvent.keyDown(slider(), { code: "ArrowRight", key: "ArrowRight" });
  fireEvent.change(slider(), { target: { value: "11" } });
  expect(sent).toEqual(['{"pan":12}', '{"pan":11}']);
});
test("two arrow keys at once leave nothing behind", async () => {
  render(<JointsPanel />);
  await shown();
  const key = (what: "keyDown" | "keyUp", code: string) => fireEvent[what](slider(), { code, key: code });
  key("keyDown", "ArrowRight"); key("keyDown", "ArrowLeft"); key("keyUp", "ArrowLeft"); key("keyUp", "ArrowRight");
  act(() => receive(status({ ...sim, stops: 1 })));
  fireEvent.change(slider(), { target: { value: "20" } }); // nothing holds it: this is a new wish
  expect(sent).toEqual(['{"pan":20}']);
});
test("a slider that goes away while it is dragged leaves nothing behind", async () => {
  render(<JointsPanel />);
  await shown();
  fireEvent.pointerDown(slider());
  act(() => receive(status({ ...sim, state: "TELEOP" }))); // its pointer-up never comes
  act(() => receive(status(sim)));
  fireEvent.change(slider(), { target: { value: "20" } }); // a screen reader: no pointer, no key
  expect(sent).toEqual(['{"pan":20}']);
});
test("someone without a leader arm is told how to move the simulated one", async () => {
  resetPanel({ ...sim, state: "DISCONNECTED", movable: {} });
  render(<Actions settled />);
  expect(await screen.findByText("Connect, then move its joints with the sliders. This device has no leader arm.")).toBeTruthy();
  act(() => receive(status(sim)));
  expect(screen.getByText("Move the joints with the sliders under Joints.")).toBeTruthy();
  act(() => receive(status({ ...sim, state: "PARKING", job: { phase: "by_hand" } } as Parameters<typeof status>[0])));
  expect(screen.getByText("Moving where you put it…")).toBeTruthy();
});
