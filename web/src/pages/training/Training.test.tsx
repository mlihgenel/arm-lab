import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test, vi } from "vitest";
import { parseRoute } from "../../routes";
import { resetModels } from "../../state/models";
import { resetRounds } from "../../state/rounds";
import { loadTraining, resetTraining, type Metrics, type Run } from "../../state/training";
import { usePanel } from "../../state/panel";
import { json, resetPanel, status } from "../../test/panel";
import { run } from "../../test/training";
import { DialogSafety } from "../../ui";
import Training from "./Training";

let runs: Run[];
let numbers: Record<string, Partial<Metrics>>;
let others: Record<string, () => Response>;
let sent: { path: string; body: unknown }[];
const row = (step: number, loss: number | null, more = {}) => ({ step, time: 1000 + step, loss, l1: null, lr: 1e-5, ...more });
const metrics = (over: Partial<Metrics> = {}): Metrics => ({ points: [row(200, 2), row(400, 0.5)], spacing: 200, first: 0, steps: 1000, bad: 0, more: [], has: [], ...over });
const more = (step: number, over = {}) => ({ step, grad: null, epoch: null, rate: null, data_s: null, step_s: null, mem_gb: null, ...over });

beforeEach(() => {
  resetPanel({}); resetTraining(); resetModels(); resetRounds();
  [runs, numbers, others, sent] = [[run()], {}, {}, []];
  vi.stubGlobal("fetch", vi.fn(async (path: string, options?: RequestInit) => {
    if (options?.method === "POST") sent.push({ path, body: JSON.parse((options.body as string) ?? "null") });
    if (others[path]) return others[path]();
    const id = /^\/api\/training\/([^/]+)\/metrics$/.exec(path)?.[1];
    if (id) return json(metrics(numbers[id]));
    if (path === "/api/training" || path === "/api/training/refresh") return json({ runs, look: false, unknown: 0 });
    if (path === "/api/models") return json({ models: [] });
    if (path === "/api/evaluations") return json({ rounds: [], broken: [] });
    return json({ error: `no ${path}` }, 404);
  }));
});
async function open(hash: string) {
  await act(async () => { location.hash = hash; });
  return render(<DialogSafety value={<button type="button">E-STOP</button>}><Training parts={parseRoute(hash).parts} /></DialogSafety>);
}
const chart = (name: string) => screen.findByRole("figure", { name });

test("a running training shows its step, the time left and the most it can cost", async () => {
  await open("#/training/run/r1");
  const detail = await screen.findByRole("article");
  expect(within(detail).getByText("step 400 of 1000")).toBeTruthy();
  expect(detail.textContent).toContain("about 30 min left (estimate)");
  expect(detail.textContent).toContain("about $0.41 of at most $2.00");
});
test("a metric without values is not shown", async () => {
  numbers.r1 = { more: [more(200, { grad: 3 }), more(400, { grad: 2 })], has: ["grad"] };
  await open("#/training/run/r1");
  const second = await screen.findByRole("combobox", { name: "Second chart" });
  expect(within(second).getAllByRole("option").map((one) => one.textContent)).toEqual(["None", "Gradient size"]);
  expect(screen.queryByText("GPU memory")).toBeNull();
  expect(screen.getByText(/The learning rate is 1e-5 all the time/)).toBeTruthy();
});
test("the second chart is chosen, not piled up", async () => {
  numbers.r1 = { more: [more(200, { data_s: 0.1, step_s: 0.4 }), more(400, { data_s: 0.1, step_s: 0.2 })], has: ["data_s", "step_s"] };
  await open("#/training/run/r1");
  await chart("Loss");
  expect(screen.getAllByRole("figure")).toHaveLength(1);
  await userEvent.selectOptions(screen.getByRole("combobox", { name: "Second chart" }), "Waiting for data (%)");
  expect((await chart("Waiting for data (%)")).textContent).toContain("50");
  expect(screen.getAllByRole("figure")).toHaveLength(2);
});
test("a gap in the log is told", async () => {
  numbers.r1 = { points: [row(200, 2), row(800, 1)] };
  await open("#/training/run/r1");
  expect(await screen.findByText(/Some of the log is missing/)).toBeTruthy();
});
test("the arrow keys move the reading, and Space is left to the emergency stop", async () => {
  await open("#/training/run/r1");
  const slider = within(await chart("Loss")).getByRole("slider");
  expect(slider.getAttribute("aria-valuetext")).toContain("step 400: 0.5");
  slider.focus();
  await userEvent.keyboard("{ArrowLeft}");
  expect(slider.getAttribute("aria-valuetext")).toContain("step 200: 2");
  const space = new KeyboardEvent("keydown", { key: " ", bubbles: true, cancelable: true });
  slider.dispatchEvent(space);
  expect(space.defaultPrevented).toBe(false);
});
test("a training is stopped only after a question, in a dialog with the emergency stop", async () => {
  others["/api/training/r1/cancel"] = () => json({ run: run({ state: "cancelled" }) });
  await open("#/training/run/r1");
  await userEvent.click(await screen.findByRole("button", { name: "Stop training" }));
  const dialog = screen.getByRole("dialog");
  expect(within(dialog).getByRole("button", { name: "E-STOP" })).toBeTruthy();
  expect(sent.some(({ path }) => path.endsWith("/cancel"))).toBe(false);
  await userEvent.click(within(dialog).getByRole("button", { name: "Stop training" }));
  await waitFor(() => expect(sent.filter(({ path }) => path === "/api/training/r1/cancel")).toHaveLength(1));
  expect(screen.queryByRole("dialog")).toBeNull();
});
test("the question about stopping goes away when the training ended meanwhile", async () => {
  await open("#/training/run/r1");
  await userEvent.click(await screen.findByRole("button", { name: "Stop training" }));
  runs = [run({ state: "done", output_state: "verified" })];
  await act(async () => { await loadTraining(); });
  expect(screen.queryByRole("dialog")).toBeNull();
});
test("one that nobody confirmed cannot be stopped from here, and a viewer stops nothing", async () => {
  runs = [run({ state: "submission_unknown", step: null })];
  const { unmount } = await open("#/training/run/r1");
  expect((await screen.findByRole("article")).textContent).toContain("do not start it again");
  expect(screen.queryByRole("button", { name: "Stop training" })).toBeNull();
  unmount();
  runs = [run()];
  resetPanel({ operator: false as never });
  await open("#/training/run/r1");
  expect((await screen.findByRole<HTMLButtonElement>("button", { name: "Stop training" })).disabled).toBe(true);
});
test("the log is read when it is asked for", async () => {
  others["/api/training/r1/log"] = () => json({ log: "step:200 loss:2.0" });
  await open("#/training/run/r1");
  await userEvent.click(await screen.findByRole("button", { name: "Show log" }));
  expect(await screen.findByText(/loss:2.0/)).toBeTruthy();
});
test("an address of a training that is gone says so", async () => {
  await open("#/training/run/zzz");
  expect(await screen.findByText(/There is no training with this address/)).toBeTruthy();
});
test("a list that cannot be read keeps the last one", async () => {
  await open("#/training");
  expect((await screen.findAllByRole("link", { name: /pencil/ })).length).toBe(1);
  others["/api/training"] = () => json({ error: "x" }, 500);
  await act(async () => { await loadTraining(); });
  expect(screen.getByText(/Could not read the training list/).textContent).toContain("This is the last list.");
  expect(screen.getAllByRole("link", { name: /pencil/ }).length).toBe(1);
});
test("the list of models asks for a model", async () => {
  await open("#/training/models");
  expect(await screen.findByText("Choose a model to see how it was trained.")).toBeTruthy();
});
test("no trainings yet leads to a new one", async () => {
  runs = [];
  await open("#/training");
  expect(await screen.findByRole("heading", { name: "No trainings yet" })).toBeTruthy();
  await userEvent.click(screen.getAllByRole("button", { name: "New training" })[0]!);
  expect(location.hash).toBe("#/training/new");
});

test("compare draws the ticked trainings together and lists only what differs", async () => {
  runs = [run({ id: "a", dataset: "one", state: "done" }), run({ id: "b", dataset: "two", state: "done", steps: 2000 }), run({ id: "c", dataset: "three", state: "done" })];
  others["/api/models"] = () => json({ models: [{ id: "a", dataset: "one", steps: 1000, finished_at: null, downloaded: true, problem: null, calibration_known: true, job: null,
    tries: [{ id: "1", worked: true, target: "real" }, { id: "2", worked: false, target: "real" }, { id: "3", worked: true, target: "sim" }] }] });
  const { unmount } = await open("#/training");
  for (const name of ["one", "two"]) await userEvent.click(await screen.findByRole("checkbox", { name: `Compare ${name}` }));
  await userEvent.click(screen.getByRole("button", { name: "Compare 2" }));
  expect(location.hash).toBe("#/training/compare/a,b");
  unmount();
  await open(location.hash);
  const loss = await chart("Loss");
  await waitFor(() => expect(loss.querySelectorAll("path[data-line]")).toHaveLength(2));
  const settings = screen.getByRole("table", { name: "What differs" });
  expect(within(settings).getAllByRole("rowheader").map((one) => one.textContent)).toEqual(["Steps"]);
  const results = screen.getByRole("table", { name: "On the arm" });
  expect(within(results).getByRole("row", { name: /Real arm/ }).textContent).toContain("1 of 2");
  expect(within(results).getByRole("row", { name: /Simulation/ }).textContent).toContain("1 of 1");
});
test("one training alone is not compared", async () => {
  await open("#/training/compare/r1");
  expect(await screen.findByText(/Choose two to four trainings/)).toBeTruthy();
});

test("a model leads to Run, and is trained further only with what Hugging Face has", async () => {
  runs = [run({ state: "done", output_state: "verified" })];
  others["/api/training/r1/model"] = () => json({ ok: true, model: { id: "r1", commit: "c", finished: true, checkpoint_step: null } });
  await open("#/training/model/r1");
  await userEvent.click(await screen.findByRole("button", { name: "Run it" }));
  expect(location.hash).toBe("#/run/r1");
  await waitFor(() => expect(screen.getByRole<HTMLButtonElement>("button", { name: "Train on other data" }).disabled).toBe(false));
  expect(screen.getByRole<HTMLButtonElement>("button", { name: "Continue training" }).disabled).toBe(true);
  expect(screen.getByText(/There is no complete checkpoint/)).toBeTruthy();
});
test("a model shows its rounds, but a blind one that goes on tells no result", async () => {
  runs = [run({ state: "done", output_state: "verified" })];
  const round = { target: "real", created_at: "2026-12-21T10:00:00", closed_at: null, models: 2, done: 3, total: 10 };
  others["/api/evaluations"] = () => json({ broken: [], rounds: [
    { ...round, id: "x", title: "Day one", results: { r1: { worked: 2, total: 3 } } },
    { ...round, id: "y", title: "Secret", results: null },
    { ...round, id: "z", title: "Of others", results: { other: { worked: 1, total: 3 } } },
  ] });
  await open("#/training/model/r1");
  const known = await screen.findByRole("link", { name: "Day one" });
  expect(known.getAttribute("href")).toBe("#/run/round/x");
  expect(known.closest("li")!.textContent).toContain("2 of 3");
  expect(screen.queryByText("Secret")).toBeNull();
  expect(screen.queryByText("Of others")).toBeNull();
});
test("a tab that lost control shows why nothing can be started", async () => {
  runs = [run({ state: "done", output_state: "verified" })];
  others["/api/training/r1/model"] = () => json({ ok: true, model: { id: "r1", commit: "c", finished: true, checkpoint_step: 400 } });
  await open("#/training/model/r1");
  await waitFor(() => expect(screen.getByRole<HTMLButtonElement>("button", { name: "Continue training" }).disabled).toBe(false));
  act(() => usePanel.setState({ status: status({ operator: false as never }) }));
  expect(screen.getByRole<HTMLButtonElement>("button", { name: "Continue training" }).disabled).toBe(true);
});
