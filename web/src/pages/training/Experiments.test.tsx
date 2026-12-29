import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test, vi } from "vitest";
import { parseRoute } from "../../routes";
import { resetExperiments, type Experiment } from "../../state/experiments";
import { resetModels } from "../../state/models";
import { usePrefs } from "../../state/prefs";
import { resetRounds } from "../../state/rounds";
import { resetTraining, type Run } from "../../state/training";
import { card, chat } from "../../test/chat";
import { experiment, round, step, T } from "../../test/experiment";
import { json, resetPanel } from "../../test/panel";
import { run } from "../../test/training";
import { DialogSafety } from "../../ui";
import Training from "./Training";

let all: Experiment[];
let runs: Run[];
let others: Record<string, () => Response>;
let sent: { path: string; body: unknown }[];

beforeEach(() => {
  localStorage.clear();
  resetPanel({}); resetTraining(); resetModels(); resetRounds(); resetExperiments();
  usePrefs.setState({ assistant: true });
  [all, runs, others, sent] = [[experiment()], [], {}, []];
  vi.stubGlobal("fetch", vi.fn(async (path: string, options?: RequestInit) => {
    if (options?.method === "POST") sent.push({ path, body: JSON.parse((options.body as string) ?? "null") });
    if (others[path]) return others[path]();
    if (path === "/api/experiments") return json({ experiments: all, unreadable: [] });
    const one = all.find(({ id }) => path.startsWith(`/api/experiments/${id}`));
    if (one) return json({ ok: true, experiment: one });
    if (path === "/api/training" || path === "/api/training/refresh") return json({ runs, look: false, unknown: 0 });
    if (path === "/api/models") return json({ models: [] });
    if (path === "/api/evaluations") return json({ rounds: [], broken: [] });
    return json({ error: `no ${path}` }, 404);
  }));
});
async function open(hash = "#/training/experiments/e1") {
  await act(async () => { location.hash = hash; });
  return render(<DialogSafety value={<button type="button">E-STOP</button>}><Training parts={parseRoute(hash).parts} /></DialogSafety>);
}
const page = () => screen.findByRole("article");
const steps = async () => within(await screen.findByRole("list", { name: "Steps" })).getAllByRole("listitem");
const region = (name: string) => screen.findByRole("region", { name });
const press = async (name: string | RegExp) => userEvent.click(await screen.findByRole("button", { name }));

test("the experiments are beside the trainings and the models", async () => {
  await open("#/training");
  await userEvent.click(await screen.findByRole("radio", { name: "Experiments" }));
  expect(location.hash).toBe("#/training/experiments");
});
test("without an address the one that goes on is shown, and the others are named", async () => {
  all = [experiment({ id: "e2", goal: "A newer one that is over", state: "ended", end: "stopped" }), experiment()];
  await open("#/training/experiments");
  expect(within(await page()).getByRole("heading", { level: 2, name: "Put the red cube in the tray" })).toBeTruthy();
  expect(within(await region("Other experiments")).getByRole("link", { name: "A newer one that is over" })).toHaveAttribute("href", "#/training/experiments/e2");
});
test("without any it says how one begins", async () => {
  all = [];
  await open("#/training/experiments");
  expect(await screen.findByText("No experiments yet")).toBeTruthy();
  expect(screen.getByRole("button", { name: "Ask the assistant" })).toBeTruthy();
});
test("one that is not there is told", async () => {
  await open("#/training/experiments/zz");
  expect(await screen.findByText("There is no such experiment on this computer.")).toBeTruthy();
});
test("a damaged record says why it is not shown", async () => {
  others["/api/experiments/e1"] = () => json({ ok: false, error: "The record of this experiment is damaged." }, 500);
  await open();
  expect(await screen.findByText(/The record of this experiment is damaged\./)).toBeTruthy();
});

test("the head tells the goal, the scene with its gripper and that all is simulated", async () => {
  await open();
  const shown = await page();
  expect(shown.textContent).toContain("Goal: it works at 16 of 20 places");
  expect(shown.textContent).toContain("Scene red-cube-tray, gripper turned 270°. In simulation only.");
  expect(within(shown).getByText("At work")).toBeTruthy();
});

test("steps are told newest first, each with its result and why", async () => {
  all = [experiment({
    names: { "run-a": 'the model of "red" (40,000 steps)' },
    steps: [
      step(1, "episodes", { episodes: 200, made: 200, dataset: "red-200", result: { job: "done", episodes: 200, tries: 210 }, why: "There is no dataset of this scene." }),
      step(2, "training", { training: "run-a", result: { training: "done", model: "run-a" } }),
      step(3, "exam", { result: { round: "x3", scores: { "run-a": [12, 20] } } }),
      step(4, "merge", { dataset: "red-260", result: { job: "done" } }),
      step(5, "episodes", { episodes: 60, state: "failed", made: 0, result: { job: "failed" }, job: "j5" }),
    ],
  })];
  runs = [run({ id: "run-a", steps: 40000, cost: "0.92", state: "done" })];
  await open();
  const rows = await steps();
  expect(rows.map((row) => within(row).getByRole("heading").textContent)).toEqual([
    "5. Make 60 episodes", "4. Join the datasets", "3. Test at 20 places", "2. Train a model", "1. Make 200 episodes",
  ]);
  expect(rows[4]!.textContent).toContain("200 episodes were kept, from 210 tries.");
  expect(rows[4]!.textContent).toContain("Why: There is no dataset of this scene.");
  expect(rows[4]!.textContent).toContain("14 min");
  await waitFor(() => expect(rows[3]!.textContent).toContain("40,000 steps for $0.92. You approved the price."));
  expect(rows[2]!.textContent).toContain("It worked 12 times. The goal is 16.");
  expect(rows[1]!.textContent).toContain("They are now red-260.");
  expect(rows[0]!.textContent).toContain("It did not work.");
  expect(within(rows[0]!).getByRole("link", { name: "Open it" })).toHaveAttribute("href", "#/activity/j5");
  expect(within(rows[2]!).getByRole("link", { name: "Open it" })).toHaveAttribute("href", "#/run/round/x3");
  expect(within(rows[3]!).getByRole("link", { name: "Open it" })).toHaveAttribute("href", "#/training/run/run-a");
  expect(within(rows[4]!).getByRole("link", { name: "Open it" })).toHaveAttribute("href", "#/datasets/red-200");
});
test("a test of two models names each by the step that made it", async () => {
  all = [experiment({ names: { a: "the first", b: "the model of something" }, steps: [
    step(1, "training", { training: "a", result: { training: "done", model: "a" } }), step(2, "exam", { result: { round: "x", scores: { a: [12, 20], b: [17, 20] } } }),
  ] })];
  await open();
  expect((await steps())[0]!.textContent).toContain("Model of step 1: 12 of 20. The model of something: 17 of 20.");
});
test("a training that runs says how far it is", async () => {
  all = [experiment({ state: "waiting_job", steps: [step(1, "training", { state: "running", training: "r1", ended_at: null })] })];
  runs = [run()];
  await open();
  const row = (await steps())[0]!;
  await waitFor(() => expect(row.textContent).toContain("step 400 of 1000"));
  expect(within(await page()).getByText("Working on a step")).toBeTruthy();
});

test("a training that waits leads to its price, and can be turned down", async () => {
  all = [experiment({ state: "waiting_person", steps: [step(6, "training", { state: "asked", ended_at: null, card: "k6", chat: "c6", dataset: "red-260" })] })];
  others["/api/chat/c6"] = () => json({ ok: true, ...chat([], [card({ id: "k6", kind: "training", body: { dataset: "red-260", dataset_id: "d260", continue_from: null, steps: 40000 } })], "c6") });
  await open();
  const row = (await steps())[0]!;
  expect(await within(row).findByRole("link", { name: "See the price" })).toHaveAttribute("href", "#/training/new/dataset/d260/chat-c6-k6");
  expect(row.textContent).toContain("40,000 steps. Nothing starts before you approve the price.");
  expect(within(await page()).getByText("Waiting for you")).toBeTruthy();
  await userEvent.click(within(row).getByRole("button", { name: "Not now" }));
  expect(sent.filter(({ path }) => path.startsWith("/api/chat"))).toEqual([{ path: "/api/chat/c6/cards/k6", body: { outcome: "declined" } }]);
});
test("a card whose dataset was changed since does not lead to a price", async () => {
  all = [experiment({ state: "waiting_person", steps: [step(6, "training", { state: "asked", ended_at: null, card: "k6", chat: "c6" })] })];
  others["/api/chat/c6"] = () => json({ ok: true, ...chat([], [card({ id: "k6", kind: "training", changed: true, body: { dataset: "red", dataset_id: "d", continue_from: null, steps: 1 } })], "c6") });
  await open();
  expect(await screen.findByText(/This was changed since/)).toBeTruthy();
  expect(screen.queryByRole("link", { name: "See the price" })).toBeNull();
  expect(screen.getByRole("button", { name: "Not now" })).toBeEnabled();
});

test("the newest test of each model is drawn against the goal", async () => {
  all = [experiment({ steps: [
    step(1, "training", { training: "a" }), step(2, "exam", { result: { round: "x", scores: { a: [10, 20] } } }),
    step(3, "training", { training: "b" }), step(4, "exam", { result: { round: "y", scores: { a: [12, 20], b: [17, 20] } } }), step(5, "exam", { state: "failed", result: { round: "z" } }),
  ] })];
  await open();
  const tests = await region("Tests so far");
  expect(within(tests).getAllByRole("meter").map((one) => [one.getAttribute("aria-label"), one.getAttribute("aria-valuetext")])).toEqual([["Model of step 1", "12 of 20"], ["Model of step 3", "17 of 20"]]);
  expect(tests.textContent).toContain("The line marks the goal: 16 of 20.");
});
test("where the best model works is told by area, with the weakest marked", async () => {
  all = [experiment({ best: { model: "a", worked: 12, total: 20, round: "x3" } })];
  others["/api/evaluations/x3"] = () => json(round("a", { "back left": [3, 5], "back right": [1, 5], "front left": [4, 5], "front right": [4, 5] }));
  await open();
  const areas = await region("Where the best model works");
  const cells = within(areas).getAllByRole("listitem");
  expect(cells.map((one) => one.textContent)).toEqual(["3 of 5Back left", "1 of 5Back right", "4 of 5Front left", "4 of 5Front right"]);
  expect(cells.map((one) => one.dataset.weak)).toEqual([undefined, "true", undefined, undefined]);
  expect(areas.textContent).toContain("The arm stands on this side");
});
test("areas that are all alike have no weakest one", async () => {
  all = [experiment({ best: { model: "a", worked: 8, total: 10, round: "x3" } })];
  others["/api/evaluations/x3"] = () => json(round("a", { left: [4, 5], right: [4, 5] }));
  await open();
  const cells = within(await region("Where the best model works")).getAllByRole("listitem");
  expect(cells.map((one) => one.dataset.weak)).toEqual([undefined, undefined]);
});
test("the limits say what is used, and trainings have a price of their own", async () => {
  all = [experiment({ started_at: Date.now() / 1000 - 86400 * 1.2, steps: [step(1, "training", { training: "r1" })] })];
  runs = [run({ cost: "0.92" })];
  await open();
  const limits = await region("Limits you set");
  for (const [name, value] of [["Episodes", "260 of 500"], ["Trainings", "1 of 3"], ["Answers of the assistant", "$0.34 of $2.00"], ["Ends by itself", "in 6 days"]]) {
    expect(within(limits).getByText(name!).parentElement!.textContent).toBe(`${name}${value}`);
  }
  await waitFor(() => expect(limits.textContent).toContain("Trainings have a price of their own: $0.92 so far."));
});
test("the notes stand apart from the results, as an opinion", async () => {
  all = [experiment({ notes: [{ at: T, by: "Claude", text: "It reaches too short." }, { at: T + 60, by: "Claude", text: "More episodes there." }] })];
  await open();
  const notes = await region("Notes of the assistant");
  expect(within(notes).getAllByRole("listitem").map((one) => one.querySelector("p")!.textContent)).toEqual(["More episodes there.", "It reaches too short."]);
  expect(notes.textContent).toContain("The results are in the steps.");
});

test("a person pauses it, lets it go on and ends it after a question", async () => {
  await open();
  all = [experiment({ state: "paused", paused: "stopped" })];
  await press("Pause");
  expect(sent.at(-1)!.path).toBe("/api/experiments/e1/pause");
  expect(await screen.findByText("You paused it. A job that runs goes on to its end.")).toBeTruthy();
  await press("End it");
  expect(sent.at(-1)!.path).toBe("/api/experiments/e1/pause"); // it asks first
  const dialog = screen.getByRole("dialog");
  expect(dialog.textContent).toContain("cannot go on again");
  await userEvent.click(within(dialog).getByRole("button", { name: "Keep it" }));
  all = [experiment()];
  await press("Go on");
  expect(sent.at(-1)!.path).toBe("/api/experiments/e1/go_on");
  await press("End it");
  all = [experiment({ state: "ended", end: "stopped", ended_at: T + 9000 })];
  await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "End it" }));
  expect(sent.at(-1)!.path).toBe("/api/experiments/e1/end");
  expect(await within(await page()).findByText("You ended it")).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Pause" })).toBeNull();
});
test("why it paused is told for each reason", async () => {
  for (const [paused, says] of [
    ["errors", "Three steps in a row did not work"], ["limit", "limit"], ["scene", "The scene or the gripper is another one now"], ["provider", "Anthropic"], ["idle", "did not go on"],
  ] as const) {
    all = [experiment({ state: "paused", paused })];
    resetExperiments();
    const { unmount } = await open();
    expect((await page()).textContent, paused).toContain(says);
    unmount();
  }
});
test("a refused press says why, and nothing else changes", async () => {
  await open();
  others["/api/experiments/e1/pause"] = () => json({ ok: false, error: "This experiment is over." }, 409);
  await press("Pause");
  expect(await screen.findByRole("alert")).toHaveTextContent("This experiment is over.");
});
test("a tab that only looks cannot press", async () => {
  resetPanel({ operator: false });
  await open();
  await page();
  for (const name of ["Pause", "End it"]) expect(screen.getByRole("button", { name })).toBeDisabled();
});
test("a plan that was not started waits for its start", async () => {
  all = [experiment({ state: "planned", started_at: null })];
  await open();
  expect(within(await page()).getByText("Not started")).toBeTruthy();
  await press("Start the experiment");
  expect(sent.at(-1)!.path).toBe("/api/experiments/e1/start");
  expect(screen.queryByRole("button", { name: "Pause" })).toBeNull();
});

const over = (worked: number, end: Experiment["end"]) => experiment({
  state: "ended", end, ended_at: T + 25_000, best: { model: "b", worked: 17, total: 20, round: "y" }, left: { episodes: 240, trainings: 1, usd: 1.29 }, paid: 0.71,
  steps: [
    step(1, "training", { training: "a" }), step(2, "exam", { result: { round: "x", scores: { a: [12, 20] } } }), step(3, "training", { training: "b" }),
    step(4, "exam", { result: { round: "y", scores: { a: [12, 20], b: [17, 20] } } }), step(5, "final_exam", { result: { round: "z", scores: { b: [worked, 50] } } }),
  ],
});
test("a reached goal shows the last test, all tests, and what is not known", async () => {
  all = [over(43, "reached")];
  runs = [run({ id: "a", cost: "0.92" }), run({ id: "b", cost: "0.95" })];
  others["/api/evaluations/z"] = () => json(round("b", { left: [22, 25], right: [21, 25] }, [0.738, 0.93]));
  await open();
  expect(within(await page()).getByText("Goal reached")).toBeTruthy();
  const result = await region("Result");
  expect(result.textContent).toContain("43 of 50");
  expect(result.textContent).toContain("places it had never been tested at. The goal was 40.");
  expect(within(result).getAllByRole("row").map((row) => [...row.children].map((cell) => cell.textContent))).toEqual([
    ["Test", "Model of step 1", "Model of step 3"], ["Step 2, 20 places", "12", "–"], ["Step 4, 20 places", "12", "17"], ["Step 5, 50 places", "–", "43"],
  ]);
  const unknown = await region("What is not known");
  expect(unknown.textContent).toContain("How it works on the real arm. All tests were in simulation.");
  await waitFor(() => expect(unknown.textContent).toContain("with 50 places it is probably between 74 and 93 percent"));
  const took = await region("What it took");
  expect(took.textContent).toContain("Episodes260");
  await waitFor(() => expect(took.textContent).toContain("Trainings2, for $1.87"));
  expect(took.textContent).toContain("Answers of the assistant$0.71");
  expect(within(await region("Where it works")).getAllByRole("listitem")).toHaveLength(2); // of the last test, not of the one before
  expect(screen.getByRole("link", { name: "Run this model" })).toHaveAttribute("href", "#/run/b");
  expect(screen.queryByRole("region", { name: "Limits you set" })).toBeNull();
});
test("a goal that was missed in the last test is not called reached", async () => {
  all = [over(39, "not_reached")];
  await open();
  expect(within(await page()).getByText("Goal not reached")).toBeTruthy();
  expect((await region("Result")).textContent).toContain("39 of 50");
});
test("one that ended without a last test shows no rate", async () => {
  all = [experiment({ state: "ended", end: "not_reached", ended_at: T + 100 })];
  await open();
  expect((await region("Result")).textContent).toContain("No model was tested at the 50 last places.");
  expect(screen.queryByRole("link", { name: "Run this model" })).toBeNull();
  expect((await region("What is not known")).textContent).not.toContain("percent");
});
test("a cost that nobody knows is not counted as nothing", async () => {
  all = [over(43, "reached")];
  runs = [run({ id: "a", cost: "0.92" })];
  await open();
  const took = await region("What it took");
  await waitFor(() => expect(took.textContent).toContain("Trainings2, at least $0.92"));
});

test("an E-STOP says why the experiment does not go on", async () => {
  all = [experiment({ state: "paused", paused: "estop" })];
  await open();
  expect((await page()).textContent).toContain("You pressed E-STOP.");
});
test("a training that was approved but of which nothing is known leads to the trainings", async () => {
  all = [experiment({ state: "waiting_job", steps: [step(1, "training", { state: "running", ended_at: null, card: "c1", chat: "h1" })] })];
  await open();
  const [row] = await steps();
  expect(row!.textContent).toContain("You approved it. Whether it began is not known yet.");
  expect(within(row!).getByRole("link", { name: "Open it" })).toHaveAttribute("href", "#/training");
});
test("a damaged record is put aside with one press, and only by who controls the panel", async () => {
  let broken = ["bad1"];
  others["/api/experiments"] = () => json({ experiments: [], unreadable: broken });
  others["/api/experiments/bad1/put_aside"] = () => { broken = []; return json({ ok: true }); };
  await open("#/training/experiments");
  expect(await screen.findByText(/No new experiment can begin before it is put aside\. Its file stays/)).toBeTruthy();
  await press("Put it aside");
  await waitFor(() => expect(screen.queryByRole("button", { name: "Put it aside" })).toBeNull());
  expect(sent.map(({ path }) => path)).toEqual(["/api/experiments/bad1/put_aside"]);
});
test("a record that cannot be put aside says why", async () => {
  others["/api/experiments"] = () => json({ experiments: [], unreadable: ["bad1"] });
  others["/api/experiments/bad1/put_aside"] = () => json({ ok: false, error: "It could not be saved: disk error." }, 500);
  await open("#/training/experiments");
  await press("Put it aside");
  expect(await screen.findByRole("alert")).toHaveTextContent("It could not be saved: disk error.");
});
