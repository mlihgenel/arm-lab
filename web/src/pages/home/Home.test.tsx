import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test, vi } from "vitest";
import { resetConfig } from "../../state/config";
import { resetModels } from "../../state/models";
import { usePanel } from "../../state/panel";
import { setPrefs } from "../../state/prefs";
import { resetRecording, useForm, type Dataset } from "../../state/recording";
import { resetTraining, type Run } from "../../state/training";
import { front, json, resetPanel, robot, status } from "../../test/panel";
import { run } from "../../test/training";
import { Home } from "./Home";

let datasets: Dataset[], runs: Run[], tries: { id: string; worked: boolean; target: string }[];
let broken: string[], posts: string[], config: object;
const pencil: Dataset = { name: "pencil", dataset_id: "d1", root_kind: "write", recording_status: "complete", source: "real", episodes: 12, created_at: "2026-12-20T10:00:00", hub_revision: "a".repeat(40) };
beforeEach(() => {
  localStorage.clear(); location.hash = "#/home";
  resetPanel({ cameras: front as never }); resetTraining(); resetModels(); resetRecording(); resetConfig();
  datasets = [pencil]; runs = []; tries = []; broken = []; posts = []; config = {};
  vi.stubGlobal("fetch", vi.fn(async (path: string, options?: RequestInit) => {
    if (options?.method === "POST") posts.push(path);
    if (broken.includes(path)) return json({ error: "disk" }, 500);
    if (path === "/api/datasets") return json({ datasets });
    if (path.startsWith("/api/training")) return json({ runs, look: true, unknown: 0 });
    if (path === "/api/models") return json({ models: runs.filter((one) => one.output_state === "verified").map((one) => ({ id: one.id, dataset: one.dataset, steps: 1000, finished_at: null, downloaded: true, problem: null, calibration_known: true, job: null, tries })) });
    if (path === "/api/robot") return json(robot);
    return json({ mode: "run", generation: 1, ...config });
  }));
});
const next = () => screen.findByRole("region", { name: "Next step" });

test("one next step, which only leads to its page", async () => {
  render(<Home />);
  const link = within(await next()).getByRole("link", { name: "Choose the training" });
  expect(link.getAttribute("href")).toBe("#/training/new/dataset/d1");
  expect(within(await next()).getByRole("heading", { name: 'Train a model on "pencil"' })).toBeTruthy();
  await userEvent.click(within(await next()).getByRole("link", { name: "Record more instead" }));
  expect(useForm.getState()).toMatchObject({ append: true, dataset: "pencil", dataset_id: "d1" });
  expect(posts).toEqual([]); // nothing was started, and Hugging Face was not searched
});
test("nothing is suggested before the lists are here", async () => {
  let answer!: (response: Response) => void;
  const before = globalThis.fetch;
  vi.stubGlobal("fetch", vi.fn((path: string, options?: RequestInit) => (path === "/api/datasets" ? new Promise((resolve) => { answer = resolve; }) : before(path, options))));
  render(<Home />);
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 20)); });
  expect(within(await next()).queryByRole("link")).toBeNull();
  await act(async () => { answer(json({ datasets: [] })); });
  expect(await screen.findByRole("heading", { name: "Move the arm" })).toBeTruthy();
});
test("while the device is changed no list is asked for: the agent would refuse, or say that nothing is there", async () => {
  runs = [run({ state: "done", output_state: "verified", open: false })];
  resetPanel({ transitioning: true, generation: 2 });
  render(<Home />);
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 20)); });
  const asked = () => vi.mocked(fetch).mock.calls.map(([path]) => path);
  expect(asked()).not.toContain("/api/models");
  expect(asked()).not.toContain("/api/datasets");
  act(() => usePanel.setState({ status: status({ generation: 2 }) })); // the same device: only the change is over
  expect(await screen.findByText("1 model")).toBeTruthy();
  expect(await screen.findByText("12 episodes in 1 dataset")).toBeTruthy();
});
test("what the arm does now needs no list", async () => {
  broken = ["/api/datasets", "/api/training", "/api/models"];
  resetPanel({ state: "TELEOP" as never });
  render(<Home />);
  expect(within(await next()).getByRole("heading", { name: "The arm follows the leader" })).toBeTruthy();
});
test("lists that could not be read are said to be so, and are read again", async () => {
  broken = ["/api/datasets", "/api/training", "/api/models"];
  render(<Home />);
  expect((await screen.findAllByText("Could not be read")).length).toBeGreaterThanOrEqual(3);
  expect(screen.queryByText("Nothing recorded yet.")).toBeNull();
  expect(within(await next()).getByRole("heading", { name: "Operate the arm" })).toBeTruthy();
  broken = [];
  await userEvent.click(screen.getAllByRole("button", { name: "Try again" })[0]!);
  expect(await screen.findByText("12 episodes in 1 dataset")).toBeTruthy();
});
test("one list that could not be read later leaves the others", async () => {
  runs = [run({ state: "done", output_state: "verified", open: false })];
  const { unmount } = render(<Home />);
  expect(await screen.findByText("1 model")).toBeTruthy();
  unmount();
  broken = ["/api/training"];
  render(<Home />);
  expect(await screen.findAllByText("Could not be read")).toHaveLength(2); // the way, and the newest trainings
  expect(screen.queryByText("1 model")).toBeNull();
  expect(screen.getByText("12 episodes in 1 dataset")).toBeTruthy();
});
test("a failed training is called failed, not by the step it reached", async () => {
  runs = [run({ state: "failed", open: false })];
  render(<Home />);
  expect(await screen.findByText("Failed")).toBeTruthy();
  expect(screen.queryByText(/step 400/)).toBeNull();
});
test("tries of the practice model are nobody's progress", async () => {
  runs = [run({ dataset: null as never, state: "done", output_state: "verified", open: false })];
  tries = [{ id: "1", worked: true, target: "sim" }];
  render(<Home />);
  expect(await screen.findByText("No tries yet")).toBeTruthy();
});
test("practice recordings are counted apart, not left out in silence", async () => {
  datasets = [{ ...pencil, name: "try", dataset_id: "m1", source: "mock", episodes: 2 }];
  render(<Home />);
  expect(await screen.findByText("0 episodes in 0 datasets · 1 mock dataset")).toBeTruthy();
});
test("the way so far, in numbers", async () => {
  runs = [run({ id: "going" }), run({ id: "r1", state: "done", output_state: "verified", open: false })];
  tries = [{ id: "1", worked: true, target: "real" }, { id: "2", worked: false, target: "real" }, { id: "3", worked: true, target: "sim" }];
  render(<Home />);
  expect(await screen.findByText("1 model, 1 in training")).toBeTruthy();
  expect(await screen.findByText("Real arm: 1 of 2 tries worked")).toBeTruthy();
  expect(screen.getByText("Simulated arm: 1 of 1 tries worked")).toBeTruthy();
  expect(screen.getByRole("progressbar").getAttribute("aria-valuenow")).toBe("40");
});
test("a camera without a picture comes first; a missing rest pose does not hide the next step", async () => {
  resetPanel({ cameras: { front: { ...front.front, problem: "No picture for 3 s" } } as never });
  const { unmount } = render(<Home />);
  expect(await screen.findByRole("heading", { name: "Look at this first: Camera front" })).toBeTruthy();
  unmount();
  resetPanel({ cameras: front as never, rest: { available: true, valid: false } });
  render(<Home />);
  expect(await screen.findByRole("heading", { name: 'Train a model on "pencil"' })).toBeTruthy();
  expect(screen.getByText("Without one the arm drops when it lets go.")).toBeTruthy();
});
test("an arm that is not connected is not called fine", async () => {
  resetPanel({ state: "DISCONNECTED" as never, ports: { follower: true, leader: true } });
  render(<Home />);
  expect(await screen.findByText(/are checked when it is connected/)).toBeTruthy();
  expect(screen.queryByText("Everything that was checked is fine")).toBeNull();
});
test("a panel opened while a recording runs goes to it, once", async () => {
  location.hash = "";
  resetPanel({ state: "RECORDING" as never, job: { dataset: "pencil" } as never });
  render(<Home />);
  await waitFor(() => expect(location.hash).toBe("#/record"));
});
test("Home that was chosen stays, also when a recording runs or starts", async () => {
  resetPanel({ state: "RECORDING" as never, job: { dataset: "pencil" } as never });
  const { unmount } = render(<Home />);
  expect(await screen.findByRole("heading", { name: "A recording is running" })).toBeTruthy();
  expect(location.hash).toBe("#/home");
  unmount();
  location.hash = "";
  resetPanel({});
  render(<Home />);
  await next();
  act(() => usePanel.setState({ status: status({ state: "RECORDING" as never, job: { dataset: "pencil" } as never }) }));
  expect(location.hash).toBe("#/home"); // the address is kept, so that Back leads here and not to the work
});
test("a control worker that does not answer: no page is opened, and nothing is called fine", async () => {
  location.hash = "";
  resetPanel({ cameras: front as never, state: "RECORDING" as never, job: { dataset: "pencil" } as never, worker_stale: true });
  render(<Home />);
  expect(await screen.findByRole("heading", { name: "The control worker does not answer" })).toBeTruthy();
  expect(location.hash).toBe("#/home");
  expect(screen.queryByText("Everything that was checked is fine")).toBeNull();
  expect(screen.queryByText(/: Recording/)).toBeNull();
});
test("the panel opens on Operate when that was chosen, and Home can still be opened", async () => {
  setPrefs({ start: "operate" });
  try {
    location.hash = "";
    const { unmount } = render(<Home />);
    await waitFor(() => expect(location.hash).toBe("#/operate"));
    unmount();
    location.hash = "#/home";
    render(<Home />);
    await next();
    expect(location.hash).toBe("#/home");
  } finally { setPrefs({ start: "home" }); }
});
test("what was read on an earlier page suggests nothing until it is read again", async () => {
  const { unmount } = render(<Home />);
  await screen.findByRole("link", { name: "Choose the training" });
  unmount();
  let answer!: (response: Response) => void;
  const before = globalThis.fetch;
  vi.stubGlobal("fetch", vi.fn((path: string, options?: RequestInit) => (path === "/api/datasets" ? new Promise((resolve) => { answer = resolve; }) : before(path, options))));
  render(<Home />);
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 20)); });
  expect(within(await next()).queryByRole("link")).toBeNull();
  expect(screen.getByText("12 episodes in 1 dataset")).toBeTruthy(); // the last known numbers stay
  await act(async () => { answer(json({ datasets: [] })); });
  expect(await screen.findByRole("heading", { name: "Move the arm" })).toBeTruthy();
});
test("the lists are read again now and then, and when the arm or its folder changed", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    render(<Home />);
    await screen.findByText("12 episodes in 1 dataset");
    datasets = [{ ...pencil, episodes: 13 }];
    await act(() => vi.advanceTimersByTimeAsync(31_000));
    expect(await screen.findByText("13 episodes in 1 dataset")).toBeTruthy();
    datasets = [];
    await act(async () => usePanel.setState({ status: status({ cameras: front as never, generation: 2 }) }));
    expect(await screen.findByRole("heading", { name: "Move the arm" })).toBeTruthy();
  } finally { vi.useRealTimers(); }
});
test("a dataset that is only linked from another folder is not counted twice", async () => {
  datasets = [pencil, { ...pencil, dataset_id: "d9", root_kind: "read", linked: true }];
  render(<Home />);
  expect(await screen.findByText("12 episodes in 1 dataset")).toBeTruthy();
});
test("without the agent nothing old is suggested", async () => {
  render(<Home />);
  await screen.findByRole("heading", { name: 'Train a model on "pencil"' });
  act(() => usePanel.setState({ link: "lost" as never }));
  expect(screen.getByText("Waiting for the agent.")).toBeTruthy();
  expect(within(await next()).queryByRole("link")).toBeNull();
});
test("a new computer starts on the simulated arm, and the setup is a choice", async () => {
  config = { needs_setup: true }; datasets = [];
  resetPanel({ sim: true, state: "DISCONNECTED" });
  render(<Home />);
  expect(await screen.findByRole("heading", { name: "Move the simulated arm" })).toBeTruthy();
  expect(within(await next()).getByRole("link", { name: "Set up your arms" }).getAttribute("href")).toBe("#/setup");
  const now = within(screen.getByRole("heading", { name: "The arm now" }).closest("section")!);
  expect(now.getByText(/Your arms are not set up/)).toBeTruthy();
});
test("an arm without calibration is the next step, also when the lists are not here yet", async () => {
  config = { uncalibrated: ["leader"] }; broken = ["/api/datasets", "/api/training", "/api/models"];
  resetPanel({ state: "DISCONNECTED" });
  render(<Home />);
  expect((await screen.findByRole("link", { name: "Calibrate" })).getAttribute("href")).toBe("#/setup/leader");
  expect(within(await next()).getByRole("heading", { name: "Calibrate the leader" })).toBeTruthy();
});
