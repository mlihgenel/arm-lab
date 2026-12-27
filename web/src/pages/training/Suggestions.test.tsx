import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test, vi } from "vitest";
import { parseRoute } from "../../routes";
import type { Proposal } from "../../state/assistant";
import { resetConfig } from "../../state/config";
import { resetModels } from "../../state/models";
import { resetRecording } from "../../state/recording";
import { resetTraining } from "../../state/training";
import { json, resetPanel, robot, status } from "../../test/panel";
import { run } from "../../test/training";
import { DialogSafety } from "../../ui";
import { sampleDatasets } from "../datasets/fixtures";
import { Home } from "../home/Home";
import Training from "./Training";

// What an AI app suggests: it is shown, and only a person makes something of it.
const suggested = (over: Partial<Proposal> = {}): Proposal => ({
  id: "p1", kind: "training", by: "Claude", created_at: 1_766_000_000, reason: "The loss has been flat since step 48,000.", dataset: "pencil", dataset_id: "id-pencil",
  steps: 60_000, batch_size: 16, continue_from: null, episodes: null, labels: null, problem: null, ...over,
});
const review = suggested({ id: "p2", kind: "episode_review", steps: null, batch_size: null, episodes: [4, 9], reason: "The gripper never moved." });
const defaults = { steps: 50_000, batch_size: 8, flavor: "t4-small", minutes: 300 };
const plan = {
  account: "alice", dataset: "alice/pencil", revision: "abcdef1234", episodes: 30, frames: 9000, steps: 60_000, base_step: 0, batch_size: 16, hardware: "T4",
  output: "alice/pencil-act-new", start: "scratch", parent_model: null, parent_revision: null, max_usd: "2.40", minutes: 360, local_changes: false, maybe_running: [], approval: "yes-1",
};
let proposals: Proposal[], posts: { path: string; body: unknown }[];
beforeEach(() => {
  localStorage.clear(); resetPanel({}); resetTraining(); resetModels(); resetRecording(); resetConfig();
  [proposals, posts] = [[suggested(), review], []];
  vi.stubGlobal("fetch", vi.fn(async (path: string, options?: RequestInit) => {
    if (options?.method === "POST" && !path.endsWith("/refresh")) posts.push({ path, body: JSON.parse((options.body as string) ?? "null") });
    if (path === "/api/assistant/proposals") return json({ proposals });
    const gone = /proposals\/(\w+)\/dismiss$/.exec(path)?.[1];
    if (gone) { proposals = proposals.filter(({ id }) => id !== gone); return json({ ok: true }); }
    if (path === "/api/training/hardware") return json({ max_job_usd: "5.00", defaults, hardware: [{ name: "t4-small", title: "T4", usd_per_hour: "0.40", available: true }] });
    if (path === "/api/training/preview") return json({ plan });
    if (path === "/api/training/start") return json({ run: run({ id: "new", state: "scheduling" }) }, 202);
    if (path === "/api/training/m1/model") return json({ ok: true, model: { id: "m1", commit: "c", finished: true, checkpoint_step: 1000 } });
    if (path.startsWith("/api/training")) return json({ runs: [run({ id: "m1", state: "done", output_state: "verified", open: false, steps: 1000 })], look: false, unknown: 0 });
    if (path === "/api/datasets") return json({ datasets: sampleDatasets });
    if (path === "/api/robot") return json(robot);
    return json({ models: [], rounds: [], broken: [] });
  }));
});
async function open(hash: string) {
  await act(async () => { location.hash = hash; });
  return render(<DialogSafety value={<button type="button">E-STOP</button>}><Training parts={parseRoute(hash).parts} /></DialogSafety>);
}
const heading = { name: "Suggestions from AI apps" };
const card = async () => (await screen.findByRole("heading", heading)).closest("section")!;

test.each([["Home", () => render(<Home />)], ["Training", () => open("#/training")]])("%s shows who suggests what, and why", async (_, show) => {
  await show();
  const inside = within(await card());
  expect(inside.getByText("Train on pencil for 60,000 steps")).toBeTruthy();
  expect(inside.getByText("The loss has been flat since step 48,000.")).toBeTruthy();
  expect(inside.getAllByText(/^Claude/)).toHaveLength(2);
  expect(inside.getByRole("link", { name: "Review it" }).getAttribute("href")).toBe("#/training/new/dataset/id-pencil/p1");
  expect(inside.getByRole("link", { name: "Episode 9" }).getAttribute("href")).toBe("#/datasets/id-pencil/episodes/9");
  expect(posts).toEqual([]);
});
test("nothing is shown when nothing was suggested", async () => {
  proposals = [];
  await open("#/training");
  await screen.findByRole("button", { name: "New training" });
  expect(screen.queryByRole("heading", heading)).toBeNull();
});
test("a reason is text, whatever stands in it", async () => {
  proposals = [suggested({ reason: "<img src=x onerror=alert(1)> [go](https://x.example)" })];
  await open("#/training");
  const inside = await card();
  expect(inside.textContent).toContain("<img src=x onerror=alert(1)> [go](https://x.example)");
  expect(inside.querySelector("img")).toBeNull();
});
test("one that is no longer valid can only be dismissed", async () => {
  proposals = [suggested({ problem: "No longer valid: what it is about was changed or deleted." })];
  await open("#/training");
  const inside = within(await card());
  expect(inside.getByText(/No longer valid/)).toBeTruthy();
  expect(inside.queryByRole("link", { name: "Review it" })).toBeNull();
  await userEvent.click(inside.getByRole("button", { name: "Dismiss" }));
  expect(posts.map(({ path }) => path)).toEqual(["/api/assistant/proposals/p1/dismiss"]);
  await waitFor(() => expect(screen.queryByRole("heading", heading)).toBeNull());
});
test("who only watches dismisses nothing", async () => {
  resetPanel({ operator: false } as Parameters<typeof status>[0]);
  await open("#/training");
  for (const button of within(await card()).getAllByRole("button", { name: "Dismiss" })) expect(button.getAttribute("aria-disabled") ?? button.hasAttribute("disabled")).toBeTruthy();
});
test("the form opens with what was suggested, and the price and the approval stay", async () => {
  await open("#/training/new/dataset/id-pencil/p1");
  expect(await screen.findByText(/Suggested by Claude/)).toBeTruthy();
  expect((await screen.findByLabelText<HTMLInputElement>("Steps")).value).toBe("60000");
  expect(screen.getByLabelText<HTMLInputElement>("Batch size").value).toBe("16");
  expect(posts).toEqual([]); // opening it asks for no price yet
  await userEvent.click(screen.getByRole("button", { name: "Review cost" }));
  const dialog = await screen.findByRole("dialog");
  expect(posts.map(({ path }) => path)).toEqual(["/api/training/preview"]);
  await userEvent.click(within(dialog).getByRole("button", { name: "Start, at most $2.40" }));
  await waitFor(() => expect(location.hash).toBe("#/training/run/new"));
  expect(posts[1]).toMatchObject({ path: "/api/training/start", body: { dataset_id: "id-pencil", options: { steps: 60_000, batch_size: 16, minutes: 360 }, approval: "yes-1" } });
  expect(posts[2]!.path).toBe("/api/assistant/proposals/p1/dismiss"); // it was followed
});
test("going on with a training keeps its own number of steps", async () => {
  proposals = [suggested({ dataset: null, dataset_id: null, continue_from: "m1", batch_size: null, steps: 90_000 })];
  await open("#/training/new/resume/m1/p1");
  expect((await screen.findByLabelText<HTMLInputElement>(/steps/i)).value).toBe("90000");
});
test("a suggestion that is gone opens the usual form and says so", async () => {
  proposals = [];
  await open("#/training/new/dataset/id-pencil/p1");
  expect(await screen.findByText("This suggestion is no longer there. The form has the usual values.")).toBeTruthy();
  expect(await screen.findByText(/^50000 steps/)).toBeTruthy();
});

test("episode_labels shows counts, up to 12 links with overflow, and hides labels when invalid", async () => {
  const labels = [
    ...Array.from({ length: 12 }, (_, i) => ({ episode: i + 1, verdict: "completed" as const, why: null, seen: "In." })),
    ...Array.from({ length: 10 }, (_, i) => ({ episode: i + 13, verdict: "failed" as const, why: "drop" as const, seen: "Dropped." })),
    { episode: 23, verdict: "cut_short" as const, why: null, seen: "Cut." },
    { episode: 24, verdict: "cut_short" as const, why: null, seen: "Cut." },
    { episode: 25, verdict: "unsure" as const, why: null, seen: "Blocked." },
    { episode: 26, verdict: "unsure" as const, why: null, seen: "Blocked." },
  ];
  proposals = [suggested({
    id: "p3", kind: "episode_labels", dataset: "pens", dataset_id: "id-pens",
    steps: null, batch_size: null, reason: "Looked at 26 episodes.", labels,
  })];
  const view = await open("#/training");
  const inside = within(await card());
  expect(inside.getByText("How the episodes of pens went")).toBeTruthy();
  expect(inside.getByText("12 completed, 10 failed, 2 cut short, 2 unsure")).toBeTruthy();
  const links = inside.getAllByRole("link", { name: /^Episode \d+$/ });
  expect(links).toHaveLength(12);
  expect(links[0]!.getAttribute("href")).toBe("#/datasets/id-pens/episodes/13");
  expect(inside.getByText("and 2 more")).toBeTruthy();
  await userEvent.click(inside.getByRole("button", { name: "Dismiss" }));
  expect(posts.map(({ path }) => path)).toEqual(["/api/assistant/proposals/p3/dismiss"]);
  await waitFor(() => expect(screen.queryByRole("heading", heading)).toBeNull());
  view.unmount();

  // With problem set, no counts and no links are shown
  proposals = [suggested({
    id: "p4", kind: "episode_labels", dataset: "pens", dataset_id: "id-pens",
    steps: null, batch_size: null, reason: "Stale.", labels, problem: "Dataset changed.",
  })];
  await open("#/training");
  const invalid = within(await card());
  expect(invalid.getByText("Dataset changed.")).toBeTruthy();
  expect(invalid.queryByText(/completed/)).toBeNull();
  expect(invalid.queryByRole("link", { name: /^Episode/ })).toBeNull();
});
