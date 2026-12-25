import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { ack, json, resetPanel, status } from "../test/panel";
import { stop } from "./arm";
import { drop, grab, moveJoint, release, resetByHand, useByHand } from "./byHand";
import { receive, usePanel } from "./panel";

const sim: { sim: boolean; state: "IDLE"; movable: Record<string, number[]> } = { sim: true, state: "IDLE", movable: { pan: [-90, 90], jaw: [0, 100] } };
let sent: { joints: Record<string, number>; stops: number }[];
let answers: ((answer: Response) => void)[];
beforeEach(() => {
  vi.useFakeTimers();
  sent = []; answers = []; resetPanel(sim); resetByHand();
  vi.stubGlobal("fetch", vi.fn((path: string, init: RequestInit) => {
    if (path === "/api/cmd") sent.push(JSON.parse(String(init.body)).args);
    return new Promise<Response>((resolve) => answers.push(resolve));
  }));
});
afterEach(() => { resetByHand(); vi.useRealTimers(); });
const answer = async (body = ack("sim_joints")) => { answers.shift()!(body); await vi.advanceTimersByTimeAsync(100); };

test("a drag sends one place at a time, and always the newest", async () => {
  grab("pan", "p1");
  for (const value of [1, 2, 3]) moveJoint("pan", value);
  expect(sent).toEqual([{ joints: { pan: 1 }, stops: 0 }]);
  moveJoint("jaw", 40);
  await answer();
  expect(sent.slice(1)).toEqual([{ joints: { pan: 3, jaw: 40 }, stops: 0 }]);
  await answer();
  expect(sent).toHaveLength(2);
  expect(useByHand.getState().goals).toEqual({ pan: 3, jaw: 40 });
});
test("after a stop the drag that goes on moves nothing, and the next one does", async () => {
  grab("pan", "p1"); moveJoint("pan", 10); moveJoint("pan", 20);
  receive(status({ ...sim, stops: 1 }));
  moveJoint("pan", 30);
  await answer();
  expect(sent).toHaveLength(1);
  expect(useByHand.getState().goals).toEqual({});
  release("pan", "p1"); grab("pan", "p1"); moveJoint("pan", 5);
  expect(sent.at(-1)).toEqual({ joints: { pan: 5 }, stops: 1 });
});
test.each([
  ["an emergency stop", { state: "ESTOP" }], ["another move", { state: "PARKING", job: { phase: "parking" } }], ["teleop", { state: "TELEOP" }],
  ["control in another tab", { operator: false }], ["another arm", { generation: 2 }],
] as const)("%s ends it", (_name, over) => {
  grab("pan", "p1"); moveJoint("pan", 10); moveJoint("pan", 20);
  receive(status({ ...sim, ...over } as Parameters<typeof status>[0]));
  expect(useByHand.getState().goals).toEqual({});
  moveJoint("pan", 30);
  expect(sent).toHaveLength(1);
});
test("a lost connection ends it", () => {
  grab("pan", "p1"); moveJoint("pan", 10);
  usePanel.setState({ link: "lost" });
  expect(useByHand.getState().goals).toEqual({});
});
test("the arm on its way and still again changes nothing", () => {
  grab("pan", "p1"); moveJoint("pan", 10);
  receive(status({ ...sim, state: "PARKING", job: { phase: "by_hand" } } as Parameters<typeof status>[0]));
  receive(status(sim));
  expect(useByHand.getState().goals).toEqual({ pan: 10 });
});
test("a refusal is said once and ends the drag", async () => {
  grab("pan", "p1"); moveJoint("pan", 10); moveJoint("pan", 20);
  await answer(json({ type: "error", code: "busy", message: "the arm is moving" }, 409));
  expect(usePanel.getState().notices.map(({ source }) => source)).toEqual(["sim_joints"]);
  moveJoint("pan", 30);
  expect(sent).toHaveLength(1);
});
test("after Stop in this tab the refusal of what was on its way is no news", async () => {
  grab("pan", "p1"); moveJoint("pan", 10); moveJoint("pan", 20);
  const stopped = stop();
  expect(useByHand.getState().goals).toEqual({});
  answers.pop()!(ack("stop")); await stopped;
  await answer(json({ type: "error", code: "busy", message: "stopped before this command came" }, 409));
  expect(usePanel.getState().notices).toEqual([]);
  expect(vi.mocked(fetch)).toHaveBeenCalledTimes(2);
});
test("a finger that leaves another slider does not give this one back its drag", async () => {
  grab("pan", "p1"); grab("jaw", "p2"); moveJoint("pan", 10);
  receive(status({ ...sim, stops: 1 }));
  release("jaw", "p2");
  await answer();
  moveJoint("pan", 30);
  expect(sent).toHaveLength(1);
  grab("jaw", "p3"); moveJoint("jaw", 60); // a new press on the other one counts
  expect(sent.at(-1)).toEqual({ joints: { jaw: 60 }, stops: 1 });
});
test("a second hold on the same slider does not give the first one back its drag", async () => {
  grab("pan", "p1"); moveJoint("pan", 10);
  receive(status({ ...sim, stops: 1 }));
  await answer();
  grab("pan", "kArrowLeft"); moveJoint("pan", 30); release("pan", "kArrowLeft"); moveJoint("pan", 40);
  expect(sent).toHaveLength(1);
});
test("nothing is sent while an emergency stop is on its way, or while the agent does not answer", () => {
  usePanel.setState({ estop: "sending" });
  grab("pan", "p1"); moveJoint("pan", 10);
  usePanel.setState({ estop: "failed" });
  receive(status({ ...sim, worker_stale: true }));
  release("pan", "p1"); grab("pan", "p1"); moveJoint("pan", 20);
  expect(sent).toEqual([]);
});
test("an answer that comes after the drag was ended sends nothing", async () => {
  grab("pan", "p1"); moveJoint("pan", 10); moveJoint("pan", 20); drop();
  await answer();
  expect(sent).toHaveLength(1);
});
