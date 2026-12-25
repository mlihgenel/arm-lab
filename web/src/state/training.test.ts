import { beforeEach, expect, test, vi } from "vitest";
import { json, resetPanel } from "../test/panel";
import { run } from "../test/training";
import { loadMetrics, loadModelNow, loadTraining, resetTraining, startTraining, togglePicked, useTraining } from "./training";

let answers: Record<string, () => Response | Promise<Response>>;
let asked: string[];
const calls = (path: string) => asked.filter((one) => one === path).length;
beforeEach(() => {
  resetPanel({});
  resetTraining();
  asked = [];
  answers = { "/api/training": () => json({ runs: [run()], look: false, unknown: 0 }), "/api/training/refresh": () => json({ runs: [run({ step: 500 })], look: false, unknown: 2 }) };
  vi.stubGlobal("fetch", vi.fn(async (path: string) => { asked.push(path); return answers[path]!(); }));
});
const get = useTraining.getState;
const metrics = { points: [{ step: 200, time: 1, loss: 1, l1: null, lr: null }], spacing: 200, first: 0, steps: 1000, bad: 0, more: [], has: [] };

test("the tab in control asks Hugging Face about open trainings", async () => {
  await loadTraining();
  expect(get().runs[0]!.step).toBe(500);
  expect(get()).toMatchObject({ unknown: 2, loaded: true, failed: false });
});
test("a tab that only looks does not", async () => {
  resetPanel({ operator: false as never });
  await loadTraining();
  expect(asked).toEqual(["/api/training"]);
  expect(get().loaded).toBe(true);
});
test("nothing open and nothing to look for: Hugging Face is left alone", async () => {
  answers["/api/training"] = () => json({ runs: [run({ open: false, state: "done" })], look: false, unknown: 0 });
  await loadTraining();
  expect(asked).toEqual(["/api/training"]);
});
test("when Hugging Face cannot be asked the last list stays", async () => {
  answers["/api/training/refresh"] = () => json({ error: "offline" }, 409);
  await loadTraining();
  expect(get().runs).toHaveLength(1);
  expect(get().failed).toBe(true);
});
test("an older answer does not replace a newer one", async () => {
  let late!: (answer: Response) => void;
  answers["/api/training"] = () => new Promise((resolve) => { late = resolve; });
  const first = loadTraining();
  answers["/api/training"] = () => json({ runs: [], look: false, unknown: 0 });
  await loadTraining();
  late(json({ runs: [run()], look: false, unknown: 0 }));
  await first;
  expect(get().runs).toEqual([]);
  expect(calls("/api/training/refresh")).toBe(0);
});
test("the numbers are read again only when there are more", async () => {
  answers["/api/training/r1/metrics"] = () => json(metrics);
  await loadMetrics(run());
  await loadMetrics(run());
  expect(calls("/api/training/r1/metrics")).toBe(1);
  await loadMetrics(run({ loss_step: 600 }));
  await loadMetrics(run({ loss_step: 600, history_open: false })); // an older hole may be filled
  expect(calls("/api/training/r1/metrics")).toBe(3);
  await loadMetrics(run({ id: "r2", loss_step: null }));
  expect(calls("/api/training/r2/metrics")).toBe(0);
});
test("numbers that could not be read are asked for again", async () => {
  answers["/api/training/r1/metrics"] = () => json({ error: "disk" }, 500);
  await loadMetrics(run());
  expect(get().metricsFailed.r1).toBe(true);
  answers["/api/training/r1/metrics"] = () => json(metrics);
  await loadMetrics(run());
  expect(get().metricsFailed.r1).toBe(false);
  expect(get().metrics.r1!.points).toHaveLength(1);
});
test("a late answer about another model changes nothing", async () => {
  let late!: (answer: Response) => void;
  const model = (id: string) => json({ ok: true, model: { id, commit: "c", finished: true, checkpoint_step: null } });
  answers["/api/training/a/model"] = () => new Promise((resolve) => { late = resolve; });
  answers["/api/training/b/model"] = () => model("b");
  const first = loadModelNow("a");
  await loadModelNow("b");
  late(model("a"));
  await first;
  expect(get().now!.id).toBe("b");
});
test("a late first answer about a model does not replace its newer one", async () => {
  let late!: (answer: Response) => void;
  const model = (step: number) => json({ ok: true, model: { id: "a", commit: "c", finished: false, checkpoint_step: step } });
  answers["/api/training/a/model"] = () => new Promise((resolve) => { late = resolve; });
  const first = loadModelNow("a");
  answers["/api/training/a/model"] = () => model(20);
  await loadModelNow("a");
  late(model(10));
  await first;
  expect(get().now!.checkpoint_step).toBe(20);
});

const request = { dataset: "pencil", options: { steps: 1000 } };
test("without an answer a paid start is not sent again, and says that it may have started", async () => {
  answers["/api/training/start"] = () => { throw new TypeError("network"); };
  expect(await startTraining(request, "ok")).toEqual({ why: expect.stringContaining("may have started"), again: false });
  expect(calls("/api/training/start")).toBe(1);
});
test("a changed price asks for a new review; a 500 keeps its own words", async () => {
  answers["/api/training/start"] = () => json({ error: "The price changed", review: true }, 409);
  expect(await startTraining(request, "ok")).toEqual({ why: "Not started: The price changed", again: true });
  answers["/api/training/start"] = () => json({ error: "The training may be running" }, 500);
  expect(await startTraining(request, "ok")).toEqual({ why: "The training may be running", again: false });
});
test("a started training is in the list at once", async () => {
  answers["/api/training/start"] = () => json({ run: run({ id: "new", state: "scheduling" }) }, 202);
  const started = startTraining(request, "ok");
  expect(await started).toMatchObject({ run: { id: "new" } });
  const sent = vi.mocked(fetch).mock.calls.find(([path]) => path === "/api/training/start")![1]!;
  expect(JSON.parse(sent.body as string)).toEqual({ ...request, approval: "ok" });
});
test("at most four trainings are picked", () => {
  for (const id of ["a", "b", "c", "d", "e"]) togglePicked(id);
  expect(get().picked).toEqual(["a", "b", "c", "d"]);
  togglePicked("b");
  expect(get().picked).toEqual(["a", "c", "d"]);
});
test("a page that only shows the list looks for no trainings of other computers, but follows the open ones", async () => {
  answers["/api/training"] = () => json({ runs: [run({ open: false })], look: true, unknown: 0 });
  await loadTraining(false);
  expect(asked).toEqual(["/api/training"]);
  expect(get()).toMatchObject({ loaded: false, failed: false, reads: 1 }); // a page that needs the whole list still waits for it
  answers["/api/training"] = () => json({ runs: [run()], look: false, unknown: 0 });
  await loadTraining(false);
  expect(calls("/api/training/refresh")).toBe(1);
  expect(get().loaded).toBe(true);
  const bodies = () => vi.mocked(fetch).mock.calls.filter(([path]) => path === "/api/training/refresh").map(([, init]) => JSON.parse(init!.body as string));
  answers["/api/training"] = () => json({ runs: [run()], look: true, unknown: 0 });
  await loadTraining(false);
  await loadTraining();
  expect(bodies()).toEqual([{ look: false }, { look: false }, { look: true }]);
});
