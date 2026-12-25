import { expect, test } from "vitest";
import type { Metrics } from "./training";
import { differences, elapsed, health, isModel, lacks, noteOf, problemOf, progressOf, steady } from "./trainingRules";
import { run } from "../test/training";

const metrics = (losses: (number | null)[], more: Partial<Metrics["more"][number]>[] = [], spacing = 200): Metrics => ({
  points: losses.map((loss, i) => ({ step: (i + 1) * spacing, time: 1000 + i * 60, loss, l1: null, lr: null })), spacing, first: 0, steps: losses.length * spacing,
  bad: losses.filter((loss) => loss === null).length, has: [],
  more: more.map((row, i) => ({ step: (i + 1) * spacing, grad: null, epoch: null, rate: null, data_s: null, step_s: null, mem_gb: null, ...row })),
});
const falling = Array.from({ length: 50 }, (_, i) => 5 * 0.93 ** i);
const flat = Array.from({ length: 50 }, (_, i) => (i < 10 ? 5 - i * 0.4 : 1));
const keys = (...args: Parameters<typeof health>) => health(...args).map(({ key }) => key);

test("the bar is never full before the training is over", () => {
  expect(progressOf(run({ step: 1000, steps: 1000 })).value).toBe(0.99);
  expect(progressOf(run({ state: "done", output_state: "verified", step: 1000 })).value).toBe(1);
});
test("what nobody knows has no number", () => {
  expect(progressOf(run({ state: "scheduling", step: null })).value).toBeNull();
  expect(progressOf(run({ state: "running", step: null })).text).toMatch(/^Preparing/);
  expect(progressOf(run({ state: "submission_unknown", step: null })).bar).toBe(false);
});
test("a finished training without a model is not a success", () => {
  expect(progressOf(run({ state: "done", output_state: "missing" })).tone).toBe("stop");
  expect(progressOf(run({ state: "done", output_state: "pending" })).text).toMatch(/^Waiting for the model/);
});
test("the cost is called an estimate, and the limit the most", () => {
  expect(noteOf(run({ cost: "0.41", max_usd: "3.00" }))).toContain("about $0.41 of at most $3.00");
  expect(noteOf(run({ cost: null, max_usd: "3.00" }))).toContain("at most $3.00");
  expect(noteOf(run({ imported: true, cost: null }))).toContain("started on another computer");
});
test("a problem is told in words", () => {
  expect(problemOf(run({ late: true, minutes: 60 }))).toContain("will not finish within its 60 minutes");
  expect(problemOf(run({ loss_broken: true, loss: null, loss_step: 400 }))).toContain("step 400 is not a number");
  expect(problemOf(run({ check_error: "no network" }))).toContain("Could not check now: no network");
  expect(problemOf(run())).toBe("");
});
test("health tells when the loss has levelled off", () => {
  expect(keys(run(), metrics(flat))).toEqual(["level"]);
  expect(keys(run(), metrics(falling))).toEqual(["steady"]);
});
test("a short training is too short to say that", () => {
  expect(keys(run(), metrics(flat, [], 2))).toEqual(["steady"]);
  expect(keys(run(), metrics([5, 5, 5, 5]))).toEqual(["steady"]);
});
test("health tells when the GPU waits for the data, by the last ten points", () => {
  const slow = Array.from({ length: 12 }, () => ({ data_s: 0.4, step_s: 0.6 }));
  const now = [...slow, ...Array.from({ length: 10 }, () => ({ data_s: 0.01, step_s: 0.2 }))];
  expect(keys(run(), metrics(falling, slow))).toEqual(["data"]);
  expect(keys(run(), metrics(falling, now))).toEqual(["steady"]);
  expect(keys(run(), metrics(falling, [{ data_s: 0.4 }]))).toEqual(["steady"]);
});
test("a loss that was not a number comes first and names its step", () => {
  const [first] = health(run(), metrics([5, 4, null, 3]));
  expect(first).toEqual({ key: "broken", text: expect.stringContaining("at step 600") });
  expect(keys(run({ loss_broken: true, loss: null, loss_step: 800 }), undefined)).toEqual(["broken"]);
});
test("health never promises success", () => {
  for (const [r, m] of [[run(), metrics(falling)], [run(), metrics(flat)], [run({ state: "done" }), metrics(falling)]] as const) {
    for (const { text } of health(r, m)) expect(text).not.toMatch(/good|success|ready|will work|healthy/i);
  }
});
test("without numbers there is no judgement", () => { expect(keys(run({ loss_step: null, loss: null }), undefined)).toEqual(["none"]); });
test("compare lists only what differs", () => {
  const a = run({ id: "a", steps: 1000, batch_size: 8 }), b = run({ id: "b", steps: 2000, batch_size: 8 });
  const rows = differences([a, b]);
  expect(rows.map(({ label }) => label)).toEqual(["Steps"]);
  expect(rows[0]!.values).toEqual(["1000", "2000"]);
});
test("the same dataset at another commit is a difference", () => {
  const rows = differences([run({ revision: "a".repeat(40) }), run({ revision: "b".repeat(40) })]);
  expect(rows).toHaveLength(1);
  expect(rows[0]!.values[0]).toContain("aaaaaaa");
});
test("a model is finished, or was cut off after a checkpoint", () => {
  expect(isModel(run({ state: "done", output_state: "verified" }))).toBe(true);
  expect(isModel(run({ state: "cancelled", checkpoint_step: 400 }))).toBe(true);
  expect(isModel(run({ state: "running", checkpoint_step: 400 }))).toBe(false);
  expect(isModel(run({ state: "failed", checkpoint_step: null }))).toBe(false);
});
test("a model is trained further only when Hugging Face has what it needs", () => {
  const done = run({ id: "m", state: "done", output_state: "verified" });
  const now = { id: "m", commit: "c", finished: true, checkpoint_step: null, error: "" };
  expect(lacks(done, null, "finetune")).toMatch(/^Checking/);
  expect(lacks(done, { ...now, id: "other" }, "finetune")).toMatch(/^Checking/);
  expect(lacks(done, now, "finetune")).toBe("");
  expect(lacks(done, now, "resume")).toMatch(/no complete checkpoint/);
  expect(lacks(done, { ...now, checkpoint_step: 400 }, "resume")).toBe("");
  expect(lacks(done, { ...now, finished: false }, "finetune")).toMatch(/^Only a finished model/);
  expect(lacks(done, { ...now, error: "offline" }, "resume")).toContain("offline");
});
test("time is counted from the first number", () => { expect(elapsed(metrics([3, 2, 1])).map(({ x }) => x)).toEqual([0, 60, 120]); });
test("a learning rate that never changes needs no chart", () => {
  expect(steady([1e-5, 1e-5, null])).toBe(1e-5);
  expect(steady([1e-5, 2e-5])).toBeNull();
  expect(steady([])).toBeNull();
});
