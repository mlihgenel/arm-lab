import { expect, test } from "vitest";
import { run } from "../test/training";
import { status } from "../test/panel";
import type { Model } from "./models";
import type { Dataset } from "./recording";
import { suggest, type Lab } from "./suggest";

const data = (over: Partial<Dataset> = {}): Dataset => ({
  name: "pencil", dataset_id: "d1", root_kind: "write", recording_status: "complete", source: "real", episodes: 12, created_at: "2026-12-20T10:00:00", hub_revision: "abc", ...over,
});
const model = (over: Partial<Model> = {}): Model => ({
  id: "r1", dataset: "pencil", steps: 1000, finished_at: "2026-12-21T10:00:00", downloaded: true, problem: null, calibration_known: true, job: null, tries: [], ...over,
});
const done = run({ state: "done", output_state: "verified", open: false });
const lab = (over: Partial<Lab> = {}): Lab => ({ status: status(), problem: null, datasets: [data()], models: [], runs: [done], form: { dataset: "other", episodes: 5 }, ...over });
const next = (over: Partial<Lab> = {}) => suggest(lab(over));

test("no arms set up yet: set them up, in the current panel, which has that page", () => {
  expect(next({ status: status({ mode: "setup" }) })).toMatchObject({ key: "setup", href: "/#/setup" });
});
test.each([
  ["RECORDING", "recording", "#/record"], ["RESETTING", "recording", "#/record"], ["SAVING", "recording", "#/record"],
  ["POLICY", "model", "#/run"], ["REPLAY", "replay", "#/operate"], ["TELEOP", "teleop", "#/operate"],
] as const)("%s goes on: open its page", (state, key, href) => {
  expect(next({ status: status({ state }), problem: { label: "Camera", hint: "" } })).toMatchObject({ key, href });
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
test("nothing recorded: move an arm, real or simulated", () => {
  expect(next({ datasets: [] })).toMatchObject({ key: "first", href: "#/operate" });
  expect(next({ datasets: [], status: status({ sim: true }) }).title).toMatch(/simulated/);
});
test("a list that could not be read is not called empty", () => {
  expect(next({ datasets: null }).key).toBe("operate");
  expect(next({ runs: null }).key).not.toBe("train");
  expect(next({ models: null }).key).toBe("operate");
});
test("the recording on the form is continued until it has its episodes", () => {
  const found = next({ form: { dataset: "pencil", episodes: 30 } });
  expect(found).toMatchObject({ key: "more", href: "#/record" });
  expect(found.title).toBe('Record 18 more episodes of "pencil"');
  expect(next({ form: { dataset: "pencil", episodes: 12 } }).key).toBe("operate");
  expect(next({ form: { dataset: "pencil", episodes: null } }).key).toBe("operate");
  expect(next({ form: { dataset: "pencil", episodes: 13 } }).title).toBe('Record 1 more episode of "pencil"');
});
test("only a dataset that takes episodes of the arm in use is continued", () => {
  const form = { dataset: "pencil", episodes: 30 };
  expect(next({ form, status: status({ sim: true }) }).key).not.toBe("more"); // recorded with the real arm
  expect(next({ form, datasets: [data({ merged: { sources: [], by_source: {} } })] }).key).not.toBe("more");
});
test("the newest good dataset without a model: train on it, or upload it first", () => {
  const cup = data({ name: "cup", dataset_id: "d2", created_at: "2026-12-24T10:00:00" });
  const found = next({ datasets: [data(), cup] });
  expect(found).toMatchObject({ key: "train", href: "#/training/new/dataset/d2", also: { href: "#/record" } });
  expect(next({ datasets: [cup], runs: [run({ dataset: "cup", state: "failed", open: false })] }).key).toBe("train");
  expect(next({ datasets: [cup], runs: [run({ dataset: "cup" })] }).key).toBe("operate"); // it is being trained
  expect(next({ datasets: [{ ...cup, hub_revision: null }] })).toMatchObject({ key: "upload", href: "#/datasets/d2" });
  for (const bad of [{ source: "mock" }, { problems: ["x"] }, { episodes: 0 }]) expect(next({ datasets: [{ ...cup, ...bad }] }).key).toBe("operate");
});
test("the newest finished model that was never tried is tried", () => {
  expect(next({ models: [model()] })).toMatchObject({ key: "try", href: "#/run/r1" });
  expect(next({ models: [model({ tries: [{ id: "t", worked: false }] }), model({ id: "old" })] }).key).toBe("operate"); // the list is newest first
  expect(next({ models: [model({ dataset: null })] }).key).toBe("operate"); // the practice model
  expect(next({ models: [model({ problem: "another arm" })] }).key).toBe("operate");
});
test("otherwise: Operate", () => expect(next()).toMatchObject({ key: "operate", href: "#/operate" }));
