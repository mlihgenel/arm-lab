import { expect, test } from "vitest";
import { front, robot, status } from "../test/panel";
import type { Config } from "./config";
import { findings } from "./health";

const config = { mode: "run", generation: 1, temperature_c: { warn: 65, stop: 70 }, voltage_v: { follower: { warn: 11, stop: 10.5 }, leader: { warn: 4.6, stop: 4.3 } } } as Config;
const live = { follower: { age_ms: 5, suspect_joints: [], live: true } };
type Over = Parameters<typeof status>[0];
const found = (over: Over, more: Partial<Parameters<typeof findings>[0]> = {}) =>
  findings({ link: "open", status: status({ health_samples: live, ...over }), config, robot: robot as never, doctor: null, ...more });

test("everything measured is fine", () => {
  expect(found({ voltage_v: { follower: 12 }, temp_c: { follower: { pan: 30 } }, cameras: front })).toMatchObject([{ key: "fine", tone: "ok" }]);
});
test("without a connection, or without arms, nothing is called fine", () => {
  expect(found({}, { link: "lost" })).toMatchObject([{ key: "unknown", tone: "off", tab: "connection" }]);
  expect(found({}, { status: null })).toMatchObject([{ key: "unknown", tone: "off" }]);
  expect(found({ state: "DISCONNECTED" })).toMatchObject([{ key: "connect", tone: "off", fix: "operate" }]);
  expect(found({ state: "CONNECTING" })).toMatchObject([{ tone: "off" }]);
  expect(found({ mode: "setup" })).toMatchObject([{ key: "setup", tone: "off" }]);
  expect(found({ health_samples: { follower: { live: false, age_ms: 9000, suspect_joints: [] } } as never })).toMatchObject([{ key: "old", tone: "off", tab: "arms" }]);
  expect(found({}, { config: null })).toMatchObject([{ key: "unknown", tone: "off" }]); // the limits are not known yet
});
test("a worker that does not answer comes before everything that it said", () => {
  expect(found({ worker_stale: true, voltage_v: { follower: 9 } })).toMatchObject([{ key: "stale", tone: "stop", tab: "connection" }]);
});
test("the worst comes first, with the place where it is shown", () => {
  const list = found({ voltage_v: { follower: 10.8, leader: 4.2 }, temp_c: { follower: { pan: 66, jaw: 71 } }, cameras: { front: { ...front.front, problem: "No frames for 1 s" } }, camera: { problem: "No frames for 1 s" } });
  expect(list.map(({ key, tone, tab }) => [key, tone, tab])).toEqual([
    ["camera.front", "stop", "cameras"], ["volts.leader", "stop", "arms"], ["heat.follower", "stop", "arms"], ["volts.follower", "warn", "arms"],
  ]);
  expect(list[0]).toMatchObject({ fix: "reopen" });
  expect(list[2]!.text).toBe("Gripper of the follower is too hot: 71 °C.");
});
test("one cause is said once", () => {
  expect(found({ state: "ERROR", failure_hint: "undervolt", message: "voltage 9.8", voltage_v: { follower: 9.8 } }).map(({ key }) => key)).toEqual(["failure"]);
  expect(found({ state: "ERROR", failure_hint: "calib_mismatch", calibration: { follower: { id: "a", match: false, sha256: null, diff: {} } } })).toMatchObject([{ key: "failure", tab: "arms" }]);
  expect(found({ state: "ERROR", failure_hint: "overtemp", temp_c: { follower: { pan: 80 } } })).toHaveLength(1);
});
test("where a failure is explained", () => {
  const tab = (failure_hint: string) => found({ state: "ERROR", failure_hint: failure_hint as never })[0]!.tab;
  expect(["save_failed", "link_lost", "sim_lost", "port_swap"].map(tab)).toEqual(["computer", "connection", "connection", "arms"]);
  expect(found({ state: "ERROR", message: "odd" })).toMatchObject([{ text: "odd" }]);
  expect(found({ state: "ESTOP" })).toMatchObject([{ key: "failure", tone: "stop" }]);
  expect(found({ state: "ERROR", sim: true, failure_hint: "port_swap", message: "The simulation has no such port." })[0]!.text).toBe("The simulation has no such port.");
});
test("a wrong calibration and a camera that is not ready are told while the arm works", () => {
  expect(found({ calibration: { leader: { id: "a", match: false, sha256: null, diff: {} } }, cameras: { front: { ...front.front, ready: false } } }).map(({ key, tone }) => [key, tone])).toEqual([["calibration.leader", "stop"], ["camera.front", "warn"]]);
});
test("old readings of a disconnected arm raise nothing", () => {
  expect(found({ state: "DISCONNECTED", voltage_v: { follower: 3 }, temp_c: { follower: { pan: 90 } }, cameras: { front: { ...front.front, ready: false } } })).toMatchObject([{ key: "connect" }]);
});
test("installation checks that failed stay known, also without arms", () => {
  const doctor = { ok: false, failed: 1, warnings: 2, checks: [] };
  expect(found({ state: "DISCONNECTED" }, { doctor })).toMatchObject([{ key: "doctor", tone: "stop", tab: "computer" }]);
  expect(found({}, { doctor: { ...doctor, failed: 0 } })).toMatchObject([{ key: "doctor", tone: "warn" }]);
});
test("readings that are old, cannot be right, or never came are not called fine", () => {
  const sample = (over: object) => ({ health_samples: { follower: { age_ms: 5, suspect_joints: [], live: true, ...over } } }) as never;
  expect(found(sample({ age_ms: 60_000 }))).toMatchObject([{ key: "late.follower", tone: "warn", tab: "arms", text: "The follower sent no new readings for 60 s." }]);
  expect(found(sample({ suspect_joints: ["pan"] }))).toMatchObject([{ key: "suspect.follower", tone: "warn", text: "The follower gave readings that cannot be right: Shoulder pan." }]);
  expect(found({ health_samples: {} })).toMatchObject([{ key: "unmeasured", tone: "off", tab: "arms" }]);
  expect(found({}, { config: { ...config, teleop: { id: "l", port: "x" } } })).toMatchObject([{ key: "unmeasured" }]); // the leader
});
test("a camera of the device that the agent says nothing about is a problem", () => {
  expect(found({}, { config: { ...config, cameras: { front: { width: 1, height: 1 } } } })).toMatchObject([{ key: "camera.front", tone: "warn", tab: "cameras" }]);
});
test("an arm that was not found is named, under Connection", () => {
  const message = "The leader arm was not found. Plug in its USB cable, then press Connect again.";
  expect(found({ state: "ERROR", failure_hint: "arm_missing", message })).toMatchObject([{ key: "failure", tab: "connection", text: message }]);
});
test("a simulated arm without its leader has nothing left to measure", () => {
  const both = { ...config, teleop: { port: "/dev/x" } } as Config;
  expect(found({}, { config: both })).toMatchObject([{ key: "unmeasured" }]);
  expect(found({ sim: true, leader_missing: true }, { config: both })).toMatchObject([{ key: "fine", tone: "ok" }]);
});
