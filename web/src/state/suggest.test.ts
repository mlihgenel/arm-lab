import { expect, test } from "vitest";
import { run } from "../test/training";
import { status } from "../test/panel";
import type { Model } from "./models";
import type { Dataset } from "./recording";
import { suggest, type Lab } from "./suggest";

const SHA = "d".repeat(40); // what the training of the tests was trained on
const data = (over: Partial<Dataset> = {}): Dataset => ({
  name: "pencil", dataset_id: "d1", root_kind: "write", recording_status: "complete", source: "real", episodes: 12, created_at: "2026-12-20T10:00:00", hub_revision: SHA, ...over,
});
const model = (over: Partial<Model> = {}): Model => ({
  id: "r1", dataset: "pencil", steps: 1000, finished_at: "2026-12-21T10:00:00", downloaded: true, problem: null, calibration_known: true, job: null, tries: [], ...over,
});
const done = run({ state: "done", output_state: "verified", open: false });
const lab = (over: Partial<Lab> = {}): Lab => ({ status: status(), problem: null, datasets: [data()], models: [], runs: [done], goal: null, needsSetup: false, uncalibrated: [], ...over });
const next = (over: Partial<Lab> = {}) => suggest(lab(over));

test("no arms set up yet: set them up", () => {
  expect(next({ status: status({ mode: "setup" }) })).toMatchObject({ key: "setup", href: "#/setup" });
});
test.each([
  ["RECORDING", "recording", "#/record"], ["RESETTING", "recording", "#/record"], ["SAVING", "recording", "#/record"],
  ["POLICY", "model", "#/run/r%2F1"], ["REPLAY", "replay", "#/operate"], ["TELEOP", "teleop", "#/operate"],
] as const)("%s goes on: open its page", (state, key, href) => {
  expect(next({ status: status({ state, policy: { model: "r/1", attempt_trial: null } as never }), problem: { label: "Camera", hint: "" } })).toMatchObject({ key, href });
});
test.each(["ESTOP", "ERROR"] as const)("%s comes before everything that needs an arm", (state) => {
  expect(next({ status: status({ state }) })).toMatchObject({ key: "stopped", href: "#/operate" });
});
test("what is wrong with the arm or a camera is named", () => {
  const found = next({ problem: { label: "Camera front", hint: "No picture" } });
  expect(found).toMatchObject({ key: "fix", href: "#/operate", text: "No picture" });
  expect(found.title).toContain("Camera front");
});
test("a recording that was cut off is finished first", () => {
  expect(next({ datasets: [data(), data({ name: "cup", dataset_id: "d/2", recording_status: "incomplete" })] })).toMatchObject({ key: "repair", href: "#/datasets/d%2F2" });
  expect(next({ datasets: [data({ recording_status: "incomplete", root_kind: "read" })] }).key).not.toBe("repair"); // not ours to change
});
test("a model that runs as a try of a round: open the round", () => {
  expect(next({ status: status({ state: "POLICY", policy: { model: "r1", attempt_trial: "b1/3" } as never }) }).href).toBe("#/run/round/b1");
  expect(next({ status: status({ state: "POLICY" }) }).href).toBe("#/run");
});
test("a control worker that does not answer: nothing it said before is relied on", () => {
  expect(next({ status: status({ worker_stale: true, state: "RECORDING" }) })).toMatchObject({ key: "stale", href: "#/operate" });
});
test("nothing recorded: move an arm, real or simulated", () => {
  expect(next({ datasets: [] })).toMatchObject({ key: "first", href: "#/operate" });
  expect(next({ datasets: [], status: status({ sim: true }) }).title).toMatch(/simulated/);
});
test("a list that could not be read is not called empty", () => {
  expect(next({ datasets: null }).key).toBe("operate");
  expect(next({ runs: null }).key).not.toBe("train");
  expect(next({ models: null }).key).toBe("operate");
});
test("a recording that stopped before all its episodes were there is continued", () => {
  const found = next({ goal: { dataset: "pencil", episodes: 30 } });
  expect(found).toMatchObject({ key: "more", href: "#/record", prepare: { row: { dataset_id: "d1" }, episodes: 18 }, also: { href: "#/datasets/d1" } });
  expect(found.title).toBe('Record 18 more episodes of "pencil"');
  expect(next({ goal: { dataset: "pencil", episodes: 12 } }).key).toBe("operate");
  expect(next({ goal: { dataset: "gone", episodes: 30 } }).key).toBe("operate");
  expect(next({ goal: { dataset: "pencil", episodes: 900 } }).prepare?.episodes).toBe(500); // the most one recording takes
  expect(next({ goal: { dataset: "pencil", episodes: 13 } }).title).toBe('Record 1 more episode of "pencil"');
});
test("only a dataset that takes episodes of the arm in use is continued", () => {
  const goal = { dataset: "pencil", episodes: 30 };
  expect(next({ goal, status: status({ sim: true }) }).key).not.toBe("more"); // recorded with the real arm
  expect(next({ goal, status: status({ mock: true }) }).key).not.toBe("more");
  expect(next({ goal, datasets: [data({ source: "mock" })] }).key).not.toBe("more");
  expect(next({ goal, datasets: [data({ source: "mock" })], status: status({ mock: true }) }).key).toBe("more");
  expect(next({ goal, datasets: [data({ merged: { sources: [], by_source: {} } })] }).key).not.toBe("more");
});
test("the newest good dataset without a model: train on it, or upload it first", () => {
  const cup = data({ name: "cup", dataset_id: "d2", created_at: "2026-12-24T10:00:00", hub_revision: "c".repeat(40) });
  const found = next({ datasets: [data(), cup] });
  expect(found).toMatchObject({ key: "train", href: "#/training/new/dataset/d2", also: { href: "#/record" }, prepare: { row: { dataset_id: "d2" } } });
  expect(next({ datasets: [cup], status: status({ sim: true }) }).prepare).toBeUndefined(); // it takes no episodes of this arm
  expect(next({ datasets: [cup], runs: [run({ revision: cup.hub_revision!, state: "failed", open: false })] }).key).toBe("train");
  expect(next({ datasets: [cup], runs: [run({ dataset: "renamed", revision: cup.hub_revision! })] }).key).toBe("operate"); // it is being trained
  expect(next({ datasets: [{ ...cup, hub_revision: null }] })).toMatchObject({ key: "upload", href: "#/datasets/d2" });
  for (const bad of [{ source: "mock" }, { problems: ["x"] }, { episodes: 0 }]) expect(next({ datasets: [{ ...cup, ...bad }] }).key).toBe("operate");
});
test("a model of an older version of the data, or of other data with that name, does not count", () => {
  expect(next({ datasets: [data({ hub_revision: "e".repeat(40) })] }).key).toBe("train");
  expect(next({ datasets: [data({ revision_status: "local_changes" })] })).toMatchObject({ key: "upload" }); // training would read the old version
});
test("the newest finished model that was never tried is tried", () => {
  expect(next({ models: [model()] })).toMatchObject({ key: "try", href: "#/run/r1" });
  expect(next({ models: [model({ tries: [{ id: "t", worked: false }] }), model({ id: "old" })] }).key).toBe("operate"); // the list is newest first
  expect(next({ models: [model({ dataset: null })] }).key).toBe("operate"); // the practice model
  expect(next({ models: [model({ problem: "another arm" })] }).key).toBe("operate");
});
test("otherwise: Operate", () => expect(next()).toMatchObject({ key: "operate", href: "#/operate" }));
test("without arms the simulated one comes first, and the setup stands beside it", () => {
  const setup = { label: "Set up your arms", href: "#/setup" }, sim = status({ sim: true, state: "DISCONNECTED" });
  expect(next({ status: sim, needsSetup: true, datasets: [] })).toMatchObject({ key: "first", title: "Look at the simulated arm", href: "#/operate", also: setup });
  expect(next({ status: sim, needsSetup: true, datasets: [] }).text).not.toMatch(/drive it with the leader/); // there is none
  expect(next({ status: sim, needsSetup: true })).toMatchObject({ key: "operate", also: setup });
  expect(next({ status: sim, datasets: [] }).also).toBeUndefined();
});
test("an arm without calibration is calibrated before it is connected", () => {
  const off = status({ state: "DISCONNECTED" });
  expect(next({ status: off, uncalibrated: ["leader"] })).toMatchObject({ key: "calibrate", title: "Calibrate the leader", href: "#/setup/leader" });
  expect(next({ status: off, uncalibrated: ["follower", "leader"] })).toMatchObject({ title: "Calibrate your arms", href: "#/setup/follower" });
  expect(next({ status: off, uncalibrated: ["leader"], problem: { label: "USB of the leader" } }).key).toBe("fix");
  expect(next({ status: status({ sim: true, state: "DISCONNECTED" }), uncalibrated: ["leader"] }).key).not.toBe("calibrate");
});
test("arms that were just set up are connected next, by a person", () => {
  const never = { available: false, valid: false, positions: {} };
  expect(next({ status: status({ state: "DISCONNECTED", rest: never }) })).toMatchObject({ key: "connect", title: "Connect your arms", href: "#/operate" });
  expect(next({ status: status({ state: "DISCONNECTED" }) }).key).toBe("operate"); // it was in use before
  expect(next({ status: status({ state: "DISCONNECTED", rest: never, sim: true }) }).key).toBe("operate");
  expect(next({ status: status({ state: "DISCONNECTED", rest: never, mock: true }) }).key).toBe("operate");
});
