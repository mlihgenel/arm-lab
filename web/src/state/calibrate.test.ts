import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { json, resetPanel, robot, status } from "../test/panel";
import { files, port, setupAgent, type FakeSetup } from "../test/setupAgent";
import type { RobotJoint } from "../api/types.gen";
import { adoptCalibration, calibrateNext, cancelCalibration, closeCalibration, openCalibration, resetCalibration, setCalibration, useCalibration } from "./calibrate";
import { usePanel } from "./panel";
import { checkArm, enterSetup, goTo, resetSetup, setSetup, useSetup } from "./setup";
import { calMain, calPose, calRows, calView } from "./setupRules";

const joints = robot.joints as RobotJoint[];
const get = useCalibration.getState;
const main = () => calMain(get(), useSetup.getState().files, joints);
const at = (pan: [number, number, number], jaw: [number, number, number]) => ({
  pan: { raw: pan[0], deg: pan[0] / 10, min: pan[1], max: pan[2], min_deg: pan[1] / 10, max_deg: pan[2] / 10 }, jaw: { raw: jaw[0], deg: jaw[0] / 10, min: jaw[1], max: jaw[2], min_deg: jaw[1] / 10, max_deg: jaw[2] / 10 },
});
const session = (state: string, over: object = {}) => ({ ok: true, role: "leader", state, message: "", error: "", warnings: [], homed: state !== "ready", joints: at([0, 0, 0], [0, 0, 0]), full_turn: [], result: null, ...over });
let agent: FakeSetup;
const answer = (path: string, state: string, over: object = {}) => { agent.answer[`/api/setup/calibrate/${path}`] = agent.calibrating = session(state, over); };
beforeEach(async () => {
  sessionStorage.clear(); resetPanel({ mode: "setup" }); resetSetup(); resetCalibration();
  agent = setupAgent();
  await enterSetup({ generation: 1, mode: "setup" });
  setSetup({ step: "calibration", name: "lab", roles: { follower: port("f"), leader: port("l") } });
  agent.posts = [];
  vi.useFakeTimers();
});
afterEach(() => { resetCalibration(); vi.useRealTimers(); });
const asked = () => vi.mocked(fetch).mock.calls.filter(([path]) => String(path).endsWith("/calibrate/status")).length;

test("the four steps, from the question to the saved file", async () => {
  openCalibration("leader");
  expect(get().id).toBe("lab_leader");
  expect([calView(get().status), main().why]).toEqual(["prepare", "Tick the box first."]);
  await calibrateNext(joints);
  expect(agent.posts).toEqual([]); // the box
  setCalibration({ held: true });
  answer("start", "ready"); await calibrateNext(joints);
  expect(calView(get().status)).toBe("middle");
  answer("home", "recording"); await calibrateNext(joints);
  expect(main().why).toBe("Not moved yet: Shoulder pan, Gripper.");
  await calibrateNext(joints);
  expect(agent.posts).toHaveLength(2);
  agent.calibrating = session("recording", { joints: at([300, -900, 900], [0, 0, 40]) });
  await vi.advanceTimersByTimeAsync(150);
  expect(main()).toMatchObject({ why: "" });
  answer("finish", "recorded"); await calibrateNext(joints);
  expect(calView(get().status)).toBe("save");
  setCalibration({ id: " " }); expect(main().why).toBe("Give the calibration a name.");
  setCalibration({ id: "old" }); expect(main().why).toMatch(/tick the box/);
  setCalibration({ overwrite: true }); expect(main().why).toBe("");
  answer("save", "saved", { result: { id: "old", path: "/calib/old.json", backup: "/calib/old.bak" } });
  agent.checks.leader = files(["old", true]);
  await calibrateNext(joints);
  expect(agent.posts.slice(-2)).toEqual([{ path: "/api/setup/calibrate/save", body: { id: "old", overwrite: true } }, { path: "/api/setup/calibration/check", body: { role: "leader" } }]);
  expect(useSetup.getState()).toMatchObject({ limp: false, ids: { leader: "old" }, checks: { leader: { matches: ["old"] } } });
  await calibrateNext(joints);
  expect(get().role).toBeNull();
});
test("while an arm is limp the setup stays on its step, and the arm is watched", async () => {
  openCalibration("leader"); setCalibration({ held: true });
  answer("start", "ready"); await calibrateNext(joints);
  await goTo("save");
  expect(useSetup.getState().step).toBe("calibration");
  await closeCalibration();
  expect(get().role).toBe("leader");
  const before = asked();
  await vi.advanceTimersByTimeAsync(550);
  expect(asked() - before).toBeGreaterThanOrEqual(4);
});
test("an emergency stop ends it, and says what the motors hold now", async () => {
  openCalibration("leader"); setCalibration({ held: true });
  answer("start", "recording"); await calibrateNext(joints);
  agent.calibrating = session("cancelled", { message: "Stopped by the emergency stop." });
  await vi.advanceTimersByTimeAsync(150);
  expect(calView(get().status)).toBe("stopped");
  expect(useSetup.getState().limp).toBe(false);
  const before = asked();
  await vi.advanceTimersByTimeAsync(3000);
  expect(asked()).toBe(before); // nothing to watch any more
  await closeCalibration();
  expect(agent.posts.at(-1)!.path).toBe("/api/setup/calibration/check");
});
test("leaving before the middle pose changed nothing, so nothing is told", async () => {
  openCalibration("leader"); setCalibration({ held: true });
  answer("start", "ready"); await calibrateNext(joints);
  answer("cancel", "cancelled", { homed: false }); await cancelCalibration();
  expect(get().role).toBeNull();
});
test("leaving after the middle pose stays, and says that the old calibration no longer fits", async () => {
  openCalibration("leader"); setCalibration({ held: true });
  answer("start", "recording"); await calibrateNext(joints);
  answer("cancel", "cancelled"); await cancelCalibration();
  expect(get().role).toBe("leader");
  expect(calView(get().status)).toBe("stopped");
});
test("a refusal is shown, and what the arm does is asked", async () => {
  openCalibration("leader"); setCalibration({ held: true });
  agent.refuse["/api/setup/calibrate/start"] = "no answer from motor 2";
  await calibrateNext(joints);
  expect(get()).toMatchObject({ busy: false, error: "no answer from motor 2", role: "leader" });
  expect(asked()).toBe(1);
  expect(main().why).toBe("");
});
test("a lost answer is asked for again", async () => {
  openCalibration("leader"); setCalibration({ held: true });
  answer("start", "ready"); await calibrateNext(joints);
  agent.refuse["/api/setup/calibrate/status"] = "busy";
  await vi.advanceTimersByTimeAsync(700);
  agent.refuse = {}; agent.calibrating = session("recording");
  await vi.advanceTimersByTimeAsync(700);
  expect(calView(get().status)).toBe("range");
});
test("the calibration that runs already is taken up by a page that is loaded again", async () => {
  agent.calibrating = session("recording");
  await adoptCalibration();
  expect(get()).toMatchObject({ role: "leader" });
  expect(useSetup.getState().limp).toBe(true);
  resetCalibration(); setSetup({ limp: false });
  agent.calibrating = session("saved");
  await adoptCalibration();
  expect(get().role).toBeNull(); // over: nothing to take up
});
test("two presses are one", async () => {
  openCalibration("leader"); setCalibration({ held: true });
  answer("start", "ready");
  await Promise.all([calibrateNext(joints), calibrateNext(joints)]);
  expect(agent.posts).toHaveLength(1);
});
test("a tab without control changes nothing", async () => {
  openCalibration("leader"); setCalibration({ held: true });
  usePanel.setState({ status: status({ mode: "setup", operator: false }) });
  await calibrateNext(joints);
  expect(agent.posts).toEqual([]);
  await checkArm("leader");
  expect(agent.posts).toEqual([]);
});
test("an answer that comes after the setup ended opens nothing", async () => {
  openCalibration("leader"); setCalibration({ held: true });
  let give!: (answer: Response) => void;
  vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>((resolve) => { give = resolve; })));
  const late = calibrateNext(joints);
  resetCalibration();
  give(json(session("ready"))); await late;
  expect(get()).toMatchObject({ role: null, status: null });
});
test("the joint in the hand stays marked for a moment after it stopped", async () => {
  openCalibration("leader"); setCalibration({ held: true });
  answer("start", "recording"); await calibrateNext(joints);
  agent.calibrating = session("recording", { joints: at([200, 0, 200], [0, 0, 0]) });
  await vi.advanceTimersByTimeAsync(110);
  expect(get().moving).toBe("pan");
  expect(calRows(get().status!, joints, get().moving).map(({ state, said }) => [state, said])).toEqual([["ok", "OK"], ["still", "Not moved yet"]]);
  await vi.advanceTimersByTimeAsync(500);
  expect(get().moving).toBe("pan");
  await vi.advanceTimersByTimeAsync(500);
  expect(get().moving).toBeNull();
});
test("the pose shown is the one to copy, then the arm as it is", () => {
  expect(calPose(null, joints)).toEqual({ pan: 0, jaw: 50 });
  expect(calPose(session("recording", { joints: at([100, 0, 200], [30, 0, 40]) }) as never, joints)).toEqual({ pan: 10, jaw: 75 });
});
