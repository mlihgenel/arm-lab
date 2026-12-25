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
const bothFound = () => { agent.ports = { ...agent.ports, roles: { follower: port("f"), leader: port("l") } }; };
/** The page is loaded again on the calibration step, and learns of the limp arm before the rest is read. */
const enterAgain = async () => {
  resetSetup();
  await enterSetup({ generation: 1, mode: "setup", setup_id: "a" });
  setSetup({ step: "calibration" });
  resetSetup(); resetCalibration();
  agent.posts = [];
  await Promise.all([enterSetup({ generation: 1, mode: "setup", setup_id: "a" }), adoptCalibration()]);
};
const START = "/api/setup/calibrate/start", STATUS = "/api/setup/calibrate/status", CANCEL = "/api/setup/calibrate/cancel";
const lostStart = async () => {
  openCalibration("leader"); setCalibration({ held: true });
  agent.lost = [START, STATUS];
  await calibrateNext(joints);
};
test("when the answer to the start is lost the arm may be limp: nothing is left until the agent says how it is", async () => {
  await lostStart();
  expect(get()).toMatchObject({ role: "leader", unsure: true, busy: false });
  expect(main().why).toMatch(/may be limp/);
  await closeCalibration(); await goTo("cameras");
  expect(get().role).toBe("leader");
  expect(useSetup.getState()).toMatchObject({ limp: true, step: "calibration" });
  agent.lost = []; agent.calibrating = session("ready");
  await vi.advanceTimersByTimeAsync(600);
  expect(get().unsure).toBe(false);
  expect(calView(get().status)).toBe("middle"); // it had begun
});
test("a plain idle status after a lost start keeps the arm locked until the attempt is confirmed over", async () => {
  await lostStart();
  const attempt = agent.posts.at(-1)?.body?.attempt;
  expect(typeof attempt).toBe("string");
  await vi.advanceTimersByTimeAsync(1200); // asked again, without an answer
  expect(get().unsure).toBe(true);
  agent.lost = []; agent.calibrating = { ok: true, state: "idle", attempt_done: false };
  await vi.advanceTimersByTimeAsync(600);
  // A single idle answer does not prove the delayed start will not run next.
  expect(get().unsure).toBe(true);
  expect(useSetup.getState().limp).toBe(true);
  await closeCalibration(); await goTo("cameras");
  expect(get().role).toBe("leader");
  expect(useSetup.getState().step).toBe("calibration");
  // If the delayed start runs on the server later, polling catches it.
  agent.calibrating = session("ready");
  await vi.advanceTimersByTimeAsync(600);
  expect(get().unsure).toBe(false);
  expect(calView(get().status)).toBe("middle");
  expect(useSetup.getState().limp).toBe(true);
});
test("a lost start unlocks only when the agent confirms that attempt is done", async () => {
  await lostStart();
  agent.lost = []; agent.calibrating = { ok: true, state: "idle", attempt_done: true };
  await vi.advanceTimersByTimeAsync(600);
  expect(get()).toMatchObject({ unsure: false, status: null });
  expect(useSetup.getState().limp).toBe(false);
  await closeCalibration();
  expect(get().role).toBeNull();
});
test("Cancel works while it is not known whether the arm is limp, and invalidates that attempt", async () => {
  await lostStart();
  const attempt = agent.posts.at(-1)?.body?.attempt;
  agent.lost = [STATUS]; agent.answer[CANCEL] = { ok: true, state: "idle", attempt_done: true };
  await cancelCalibration();
  expect(agent.posts.at(-1)).toEqual({ path: CANCEL, body: { attempt } });
  expect(get().role).toBeNull();
  expect(useSetup.getState().limp).toBe(false);
});
test("a cancel without an answer does not close the page over a limp arm", async () => {
  await lostStart();
  agent.lost = [STATUS, CANCEL];
  await cancelCalibration();
  expect(get()).toMatchObject({ role: "leader", unsure: true });
});
test("while the start is on its way the other steps are closed", async () => {
  openCalibration("leader"); setCalibration({ held: true });
  answer("start", "ready");
  const going = calibrateNext(joints);
  expect(useSetup.getState().limp).toBe(true);
  await going;
});
test("an arm that is followed already is not asked about twice", async () => {
  openCalibration("leader"); setCalibration({ held: true });
  answer("start", "ready"); await calibrateNext(joints);
  const before = asked();
  await adoptCalibration();
  expect(asked()).toBe(before);
});
test("nothing is asked while the setup is saved or left: the agent is about to change", async () => {
  const before = asked();
  for (const change of [{ saving: true }, { saving: false, exit: "save" as const }, { exit: "cancel" as const }]) { setSetup(change); await adoptCalibration(); }
  expect(asked()).toBe(before);
});
test("a limp arm holds its port: neither arm is read by itself", async () => {
  bothFound();
  agent.calibrating = session("ready");
  await adoptCalibration();
  await enterAgain();
  expect(agent.posts).toEqual([]);
});
test("another tab calibrates the other arm: this one shows that arm", async () => {
  openCalibration("follower"); setCalibration({ held: true });
  agent.calibrating = session("recording");
  await adoptCalibration();
  expect(get()).toMatchObject({ role: "leader", held: false });
  expect(useSetup.getState().limp).toBe(true);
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
test("a stale adoption GET that finishes while saving or leaving does not switch steps", async () => {
  setSetup({ step: "save" });
  let give!: (answer: Response) => void;
  vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>((resolve) => { give = resolve; })));
  const adopting = adoptCalibration();
  setSetup({ saving: true });
  give(json(session("ready", { role: "follower" })));
  await adopting;
  expect(useSetup.getState()).toMatchObject({ saving: true, limp: false, step: "save" });
  expect(get().role).toBeNull();
});
test("a stale status GET that finishes after cancel does not reopen calibration", async () => {
  openCalibration("leader"); setCalibration({ held: true });
  answer("start", "recording"); await calibrateNext(joints);
  let giveStale!: (answer: Response) => void;
  const realFetch = vi.mocked(fetch);
  let intercepted = false;
  vi.stubGlobal("fetch", vi.fn((url: string, options?: RequestInit) => {
    if (!intercepted && String(url).includes("/calibrate/status")) {
      intercepted = true;
      return new Promise<Response>((resolve) => { giveStale = resolve; });
    }
    return realFetch(url, options);
  }));
  await vi.advanceTimersByTimeAsync(110); // starts stale GET /calibrate/status
  expect(intercepted).toBe(true);
  answer("cancel", "cancelled", { homed: true });
  await cancelCalibration();
  expect(calView(get().status)).toBe("stopped");
  expect(useSetup.getState().limp).toBe(false);
  // Now the older GET from before cancel resolves with "recording".
  giveStale(json(session("recording")));
  await vi.advanceTimersByTimeAsync(0);
  expect(calView(get().status)).toBe("stopped");
  expect(useSetup.getState().limp).toBe(false);
});
test("a stale status GET that finishes after finish POST does not revert the step", async () => {
  openCalibration("leader"); setCalibration({ held: true });
  answer("start", "recording", { joints: at([300, -900, 900], [0, 0, 200]) });
  await calibrateNext(joints);
  let giveStale!: (answer: Response) => void;
  const realFetch = vi.mocked(fetch);
  let intercepted = false;
  vi.stubGlobal("fetch", vi.fn((url: string, options?: RequestInit) => {
    if (!intercepted && String(url).includes("/calibrate/status")) {
      intercepted = true;
      return new Promise<Response>((resolve) => { giveStale = resolve; });
    }
    return realFetch(url, options);
  }));
  await vi.advanceTimersByTimeAsync(110);
  expect(intercepted).toBe(true);
  answer("finish", "recorded");
  await calibrateNext(joints);
  expect(calView(get().status)).toBe("save");
  giveStale(json(session("recording")));
  await vi.advanceTimersByTimeAsync(0);
  expect(calView(get().status)).toBe("save");
});
test("an older adoption GET does not override a newer one", async () => {
  const pending: ((answer: Response) => void)[] = [];
  vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>((resolve) => { pending.push(resolve); })));
  const first = adoptCalibration();
  const second = adoptCalibration();
  pending[1]!(json({ ok: true, state: "idle" }));
  await second;
  pending[0]!(json(session("ready", { role: "follower" })));
  await first;
  expect(get().role).toBeNull();
  expect(useSetup.getState().limp).toBe(false);
});

test("a start says how many stops were known, so that one which comes after a stop is refused", async () => {
  usePanel.setState({ status: status({ mode: "setup", state: "DISCONNECTED", stops: 3 }) });
  await lostStart();
  expect(agent.posts.at(-1)).toMatchObject({ path: START, body: { role: "leader", stops: 3 } });
  // The question about it names the same count, also after the stop.
  usePanel.setState({ status: status({ mode: "setup", state: "DISCONNECTED", stops: 4 }) });
  agent.lost = []; agent.calibrating = { ok: true, state: "idle", attempt_done: true };
  await vi.advanceTimersByTimeAsync(600);
  expect(vi.mocked(fetch).mock.calls.map(([path]) => String(path)).filter((path) => path.startsWith(STATUS)).at(-1)).toContain("stops=3");
  expect(useSetup.getState().limp).toBe(false);
});
test("each later step names the calibration that it belongs to", async () => {
  openCalibration("leader"); setCalibration({ held: true });
  agent.answer[START] = { ...session("ready"), attempt: "mine" };
  await calibrateNext(joints);
  agent.answer["/api/setup/calibrate/home"] = { ...session("recording"), attempt: "mine" };
  await calibrateNext(joints);
  expect(agent.posts.at(-1)).toEqual({ path: "/api/setup/calibrate/home", body: { attempt: "mine" } });
  // Cancel names none: it ends whatever holds the arm limp.
  await cancelCalibration();
  expect(agent.posts.at(-1)).toEqual({ path: "/api/setup/calibrate/cancel", body: undefined });
});
