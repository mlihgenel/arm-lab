import { beforeEach, expect, test, vi } from "vitest";
import { json, resetPanel, robot } from "../test/panel";
import { files, found, port, profile, setupAgent, type FakeSetup } from "../test/setupAgent";
import { calibrateOnly, resetCalibration, useCalibration } from "./calibrate";
import { usePanel } from "./panel";
import { addCamera, addFolder, checkArm, enterSetup, findCameras, goTo, identify, leaveSetup, next, preview, removeCamera, resetPorts, resetSetup, save, setCamera, setSetup, useSetup, writeFile } from "./setup";
import { armCard, cameraChip, mismatch, movedMost, nextNote, nextWhy, portCard, sizesDiffer, type Calibrating } from "./setupRules";

let agent: FakeSetup;
const get = useSetup.getState;
const said = (role: "follower" | "leader") => armCard(get(), role);
beforeEach(async () => {
  sessionStorage.clear(); resetPanel({ mode: "setup" }); resetSetup(); resetCalibration();
  agent = setupAgent();
  await enterSetup({ generation: 1, mode: "setup" });
});
const bothArms = () => { agent.ports = { ...agent.ports, roles: { follower: port("f"), leader: port("l") } }; setSetup({ roles: agent.ports.roles }); };

test("the arms are found by pulling a cable, one after the other", async () => {
  expect(nextWhy(get())).toBe("Find both arms to go on.");
  expect([portCard(get(), "follower").main, portCard(get(), "leader").main]).toEqual([true, false]);
  await identify("follower", "start");
  expect(portCard(get(), "follower")).toMatchObject({ state: "pull", say: "Unplug the follower's USB cable, then press the button." });
  await identify("follower", "removed");
  expect(portCard(get(), "follower").state).toBe("back");
  await identify("follower", "returned");
  expect(portCard(get(), "follower")).toMatchObject({ state: "found", main: false });
  expect(portCard(get(), "leader").main).toBe(true);
  expect(nextWhy(get())).toBe("Find the leader to go on.");
});
test("a refusal belongs to the arm that was looked for, and starting over clears it", async () => {
  agent.refuse["/api/setup/ports/identify"] = "unplug the cable first";
  await identify("leader", "removed");
  expect(get().portError).toEqual({ follower: "", leader: "unplug the cable first" });
  await resetPorts();
  expect(get().portError.leader).toBe("");
});
test("next goes to the next step only when nothing is missing", async () => {
  await next();
  expect(get().step).toBe("ports");
  bothArms();
  await next();
  expect(get().step).toBe("cameras");
  expect(nextNote(get())).toBe("No camera yet. You can also go on without one.");
});
test("cameras are measured; those typed by hand stay when they are searched again", async () => {
  addCamera();
  setCamera(get().cameras[0]!.key, { path: "/dev/video9" });
  agent.found = [found("front", 640), found("wrist", 1280)];
  await findCameras();
  expect(get().cameras.map(({ path, auto }) => [path, auto])).toEqual([["/dev/front", true], ["/dev/wrist", true], ["/dev/video9", false]]);
  expect(sizesDiffer(get())).toBe(true);
  expect(get().cameras.map((camera) => cameraChip(camera).text)).toEqual(["Works", "Works", "Not tried yet"]);
  removeCamera(get().cameras[1]!.key); removeCamera(get().cameras[1]!.key);
  expect(sizesDiffer(get())).toBe(false);
});
test("a camera that LeRobot cannot open is not saved", async () => {
  bothArms(); setSetup({ step: "save", ids: { follower: "f", leader: "l" } });
  agent.found = [{ ...found("front", 640), lerobot: { ok: false, error: "no mode" } }];
  await findCameras();
  expect(nextWhy(get())).toMatch(/remove it before saving/);
  await save();
  expect(agent.posts.some(({ path }) => path.endsWith("/save"))).toBe(false);
});
test("a mode that the camera did not deliver is told", async () => {
  addCamera();
  const { key } = get().cameras[0]!;
  setCamera(key, { path: "0", fps: 60 });
  agent.answer["/api/setup/camera/preview"] = { image: "data:x", width: 640, height: 480, fps: 29.5, requested: { width: 640, height: 480, fps: 60 } };
  await preview(key);
  expect(mismatch(get().cameras[0]!)).toMatch(/Asked 640×480 at 60 fps/);
  setCamera(key, { fps: 30 });
  expect(get().cameras[0]!.facts).toBeNull(); // what was measured was another mode
});
test("a camera that was removed while it was opened does not come back", async () => {
  addCamera(); addCamera();
  const [first, second] = get().cameras;
  setCamera(first!.key, { path: "0" }); setCamera(second!.key, { path: "1" });
  agent.answer["/api/setup/camera/preview"] = { image: "data:x", width: 640, height: 480, fps: 30, requested: null };
  const done = preview(first!.key);
  removeCamera(first!.key);
  await done;
  expect(get().cameras.map(({ path, image }) => [path, image])).toEqual([["1", ""]]);
});
test("both arms are compared with the files as the step opens, and a single match is taken", async () => {
  bothArms();
  agent.checks = { follower: files(["old", false], ["lab_follower", true]), leader: files(["old", false]) };
  await goTo("calibration");
  expect(get().ids.follower).toBe("lab_follower");
  expect(said("follower")).toMatchObject({ kind: "ready", said: "Its motors hold “lab_follower”." });
  expect(said("leader")).toMatchObject({ kind: "needs", main: true });
  expect(nextNote(get())).toBe("Calibrate the leader before the first Connect.");
  expect(nextNote({ ...get(), step: "save" })).toBe("Calibrate the leader before the first Connect.");
  agent.posts = [];
  await goTo("cameras"); await goTo("calibration");
  expect(agent.posts).toEqual([]); // read once
  setSetup({ ids: { follower: "old", leader: "old" } });
  expect(said("follower").kind).toBe("choose");
});
test("an arm that does not answer says why, and can be read again", async () => {
  bothArms();
  agent.refuse["/api/setup/calibration/check"] = "no answer from motor 3";
  await checkArm("follower");
  expect(said("follower")).toMatchObject({ kind: "error", tone: "stop", said: "no answer from motor 3" });
  agent.refuse = {};
  await checkArm("follower");
  expect(said("follower").kind).toBe("needs");
});
test("a tab without control reads no arm by itself", async () => {
  bothArms(); agent.posts = [];
  usePanel.setState({ status: { ...usePanel.getState().status!, operator: false } });
  await goTo("calibration");
  expect(agent.posts).toEqual([]);
  expect(said("follower").kind).toBe("unread");
});
test("a file is written to the motors, and what they hold then is read", async () => {
  bothArms();
  await writeFile("leader", files(["old", false])[0]!);
  expect(agent.posts.map(({ path, body }) => [path.split("/").at(-1), body])).toEqual([["write", { role: "leader", id: "old", path: "/calib/old.json", sha256: "sha-old", stops: 0 }], ["check", { role: "leader" }]]);
});
test("the device that uses these arms is offered for an update", async () => {
  bothArms();
  agent.answer["/api/setup/devices"] = { devices: [{ name: "broken", valid: false, same_arms: false }, { name: "lab", valid: true, same_arms: true, ids: ["f", "l"] }], default: "other" };
  await goTo("save");
  expect(get()).toMatchObject({ mode: "update", updateName: "lab" });
  expect(get().devices.map(({ name }) => name)).toEqual(["lab"]);
});
test("saving sends what was found once, and a refusal keeps everything", async () => {
  bothArms(); setSetup({ step: "save", name: " lab ", ids: { follower: " f1 ", leader: "l1" } });
  agent.found = [found("front", 640)];
  await findCameras(); addCamera(); // one without a path is nothing
  agent.refuse["/api/setup/save"] = "the leader port changed during setup. Find it again.";
  expect(await save()).toBe(false);
  expect(get()).toMatchObject({ saving: false, error: "the leader port changed during setup. Find it again." });
  agent.refuse = {}; agent.posts = [];
  const twice = [save(), save()];
  expect(await Promise.all(twice)).toEqual([true, false]);
  expect(agent.posts).toEqual([{ path: "/api/setup/save", body: { name: "lab", update: false, follower_id: "f1", leader_id: "l1", cameras: [{ name: "front", path: "/dev/front", width: 640, height: 480, fps: 30, fourcc: "MJPG" }] } }]);
});
test("setting up a device again starts from what it has and can only update it", async () => {
  resetSetup();
  await enterSetup({ generation: 2, mode: "setup", setup_cancel: true, setup_profile: profile });
  expect(get()).toMatchObject({ rerun: true, leavable: true, mode: "update", updateName: "lab", ids: { follower: "f7", leader: "l7" } });
  expect(get().cameras.map(({ name, path }) => [name, path])).toEqual([["front", "/dev/video0"]]);
  bothArms(); await goTo("save"); await save();
  expect(agent.posts.at(-1)!.body).toMatchObject({ name: "lab", update: true, calibration_dir: "/data/calib" });
});
test("a page that is loaded again comes back to the same step", async () => {
  bothArms(); agent.found = [found("front", 640)];
  await enterSetup({ generation: 1, mode: "setup", setup_id: "a" });
  await findCameras(); await goTo("cameras"); setSetup({ name: "bench" });
  resetSetup();
  await enterSetup({ generation: 1, mode: "setup", setup_id: "a" });
  expect(get()).toMatchObject({ step: "cameras", name: "bench" });
  expect(get().cameras.map(({ name, image }) => [name, image])).toEqual([["front", ""]]); // the picture is not kept
  resetSetup();
  await enterSetup({ generation: 1, mode: "setup", setup_id: "b" }); // the agent was started again, and counts from the start
  expect(get()).toMatchObject({ step: "ports", cameras: [] });
});
test("a device that is not in the list any more is not updated by a choice from before", async () => {
  bothArms(); setSetup({ mode: "update", updateName: "gone" });
  agent.answer["/api/setup/devices"] = { devices: [{ name: "lab", valid: true, same_arms: false }], default: null };
  await goTo("save");
  expect(get()).toMatchObject({ mode: "new", updateName: "lab" }); // to be chosen again
  setSetup({ mode: "update" });
  await goTo("save");
  expect(get()).toMatchObject({ mode: "update", updateName: "lab" });
});
test("an answer for the setup before this one changes nothing", async () => {
  let give!: (answer: Response) => void;
  vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>((resolve) => { give = resolve; })));
  const late = identify("follower", "start");
  resetSetup();
  give(json({ ok: true, ports: [], roles: { follower: port("f") }, pending: null, removed: {} }));
  await late;
  expect(get().roles).toEqual({});
});
test("a tab without control sends no change", async () => {
  bothArms(); addCamera(); setCamera(get().cameras[0]!.key, { path: "0" });
  agent.posts = [];
  usePanel.setState({ status: { ...usePanel.getState().status!, operator: false } });
  await identify("follower", "start"); await resetPorts(); await findCameras(); await preview(get().cameras[0]!.key); await writeFile("follower", files(["old", false])[0]!); await addFolder("/x");
  expect(agent.posts).toEqual([]);
  expect(get()).toMatchObject({ portBusy: false, finding: false, writing: { follower: false } });
  expect(get().cameras[0]!.busy).toBe(false);
});
test("another arm may be on a port that was found again: it is read anew", async () => {
  bothArms(); await goTo("calibration");
  expect(get().checks.follower).not.toBeNull();
  await identify("follower", "start"); await identify("follower", "removed"); await identify("follower", "returned");
  expect(get().checks.follower).toBeNull();
  expect(get().checks.leader).not.toBeNull();
});
test("of several files that match, none is chosen for the person", async () => {
  bothArms(); setSetup({ ids: { follower: "mine", leader: "mine" } });
  agent.checks.follower = files(["a", true], ["b", true]);
  await checkArm("follower");
  expect(get().ids.follower).toBe("mine");
  expect(said("follower").kind).toBe("choose");
});
test("a picture of the camera that was typed before is not shown for this one", async () => {
  addCamera();
  const { key } = get().cameras[0]!;
  setCamera(key, { path: "0" });
  agent.answer["/api/setup/camera/preview"] = { image: "data:x", width: 640, height: 480, fps: 30, requested: null };
  const late = preview(key);
  setCamera(key, { path: "1" });
  await late;
  expect(get().cameras[0]).toMatchObject({ path: "1", image: "", facts: null, busy: false });
});
test("the ports of the setup before stay out of this one", async () => {
  bothArms();
  const late = resetPorts();
  resetSetup();
  setSetup({ portError: { follower: "why", leader: "" } });
  await late;
  expect(get().portError.follower).toBe("why");
});
test("a first setup cannot be left: there is no device to go back to", async () => {
  agent.posts = [];
  await leaveSetup();
  expect(agent.posts).toEqual([]);
  expect(get().exit).toBe("");
});
test("the joint in the hand is the one that moved most; noise is none", () => {
  const at = (pan: number, jaw: number, state = "recording") => ({ state, joints: { pan: { raw: pan, deg: 0 }, jaw: { raw: jaw, deg: 0 } } }) as unknown as Calibrating;
  expect(movedMost(at(0, 0), at(30, 90))).toBe("jaw");
  expect(movedMost(at(0, 0), at(5, 3))).toBeNull();
  expect(movedMost(at(0, 0, "ready"), at(30, 90))).toBeNull();
  expect(robot.joints).toHaveLength(2);
});
test("a first setup can be left too, and makes a new device", async () => {
  await enterSetup({ generation: 2, mode: "setup", setup_cancel: true, setup_profile: null });
  expect(get()).toMatchObject({ rerun: false, leavable: true, mode: "new" });
  await leaveSetup();
  expect(agent.posts.at(-1)?.path).toBe("/api/setup/cancel");
});
test("only one arm is calibrated: its first step opens by itself, once its port is known", async () => {
  agent.ports = { ...agent.ports, roles: { follower: port("f"), leader: port("l") } };
  await enterSetup({ generation: 2, mode: "setup", setup_cancel: true, setup_profile: profile });
  await calibrateOnly("leader");
  expect(get().step).toBe("calibration");
  expect(useCalibration.getState().role).toBe("leader");
  expect(agent.posts.filter(({ path }) => path.includes("calibrate/"))).toEqual([]); // nothing goes limp by itself
});
test("only one arm is calibrated: a port that is not found is looked for first", async () => {
  await enterSetup({ generation: 2, mode: "setup", setup_cancel: true, setup_profile: profile });
  await calibrateOnly("leader");
  expect(get().step).toBe("ports");
  expect(useCalibration.getState().role).toBeNull();
});
