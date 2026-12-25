import { afterEach, beforeEach, expect, test } from "vitest";
import { front, resetPanel, status } from "../test/panel";
import { resetEvents, useEvents, watchEvents } from "./events";
import { notify, usePanel } from "./panel";

let off = () => {};
beforeEach(() => { resetPanel(); resetEvents(); off = watchEvents(); });
afterEach(() => off());
const next = (over: Parameters<typeof status>[0]) => usePanel.setState({ status: status(over) });
const said = () => useEvents.getState().events.map(({ text, error }) => [text, error]);

test("changes of the state are kept, newest first; the same state is no news", () => {
  next({ state: "TELEOP" }); next({ state: "TELEOP", hz: 50 }); next({ state: "ERROR", failure_hint: "undervolt", message: "9.8 V" });
  expect(said()).toEqual([["The supply voltage is low: check the power adapter. 9.8 V", true], ["Error", true], ["Teleop", false]]);
});
test("a lost connection and its return", () => {
  usePanel.setState({ link: "lost" }); usePanel.setState({ link: "open" });
  expect(said().map(([, error]) => error)).toEqual([false, true]);
});
test("a camera that stops is told once, and not again as the message of the agent", () => {
  const problem = "No frames for 1 s";
  next({ cameras: { front: { ...front.front, problem } }, camera: { problem }, message: problem });
  next({ cameras: { front: { ...front.front, problem } }, camera: { problem }, message: problem, hz: 1 });
  expect(said()).toEqual([["Camera front: No frames for 1 s", true]]);
});
test("a refusal is kept after its message went away; the same one again is counted", () => {
  notify({ text: "Not now" }); notify({ text: "Not now" });
  expect(useEvents.getState().events).toMatchObject([{ text: "Not now", error: true, count: 2 }]);
});
test("a worker that does not answer", () => {
  next({ worker_stale: true });
  expect(said()).toMatchObject([[expect.stringContaining("does not answer"), true]]);
});
test("the list does not grow for ever", () => {
  for (let i = 0; i < 300; i++) notify({ text: `n${i}` });
  expect(useEvents.getState().events).toHaveLength(200);
  expect(useEvents.getState().events[0]!.text).toBe("n299");
});
