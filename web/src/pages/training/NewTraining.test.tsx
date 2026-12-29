import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test, vi } from "vitest";
import { parseRoute } from "../../routes";
import { usePanel } from "../../state/panel";
import { useRecording } from "../../state/recording";
import { resetTraining, useTraining, type Run } from "../../state/training";
import { json, resetPanel, status } from "../../test/panel";
import { card, chat, kept } from "../../test/chat";
import { run } from "../../test/training";
import { DialogSafety } from "../../ui";
import { sampleDatasets } from "../datasets/fixtures";
import Training from "./Training";

const prices = {
  max_job_usd: "5.00", defaults: { steps: 50_000, batch_size: 8, flavor: "t4-small", minutes: 300 },
  hardware: [{ name: "t4-small", title: "T4", usd_per_hour: "0.40", available: true }, { name: "a10g-small", title: "A10G", usd_per_hour: "1.00", available: false }],
};
const plan = {
  account: "alice", dataset: "alice/pencil", revision: "abcdef1234", episodes: 30, frames: 9000, steps: 50_000, base_step: 0, batch_size: 8, hardware: "T4",
  output: "alice/pencil-act-new", start: "scratch", parent_model: null, parent_revision: null, max_usd: "2.00", minutes: 300, local_changes: false, maybe_running: [], approval: "yes-1",
};
let runs: Run[];
let others: Record<string, () => Response | Promise<Response>>;
let sent: { path: string; body: Record<string, unknown> }[];
const to = (path: string) => sent.filter((one) => one.path === `/api/training/${path}`);
beforeEach(() => {
  resetPanel({}); resetTraining();
  useRecording.setState({ datasets: [], datasetsLoaded: false, datasetsError: false });
  runs = [run({ id: "m1", state: "done", output_state: "verified", open: false, batch_size: 16, steps: 1000 })];
  sent = [];
  others = {
    "/api/training/hardware": () => json(prices), "/api/training/preview": () => json({ plan }),
    "/api/training/start": () => json({ run: run({ id: "new", state: "scheduling" }) }, 202),
    "/api/training/m1/model": () => json({ ok: true, model: { id: "m1", commit: "c", finished: true, checkpoint_step: 1000 } }),
  };
  vi.stubGlobal("fetch", vi.fn(async (path: string, options?: RequestInit) => {
    if (options?.method === "POST") sent.push({ path, body: JSON.parse((options.body as string) ?? "null") });
    if (others[path]) return others[path]();
    if (path.startsWith("/api/datasets")) return json({ datasets: sampleDatasets });
    if (path === "/api/training" || path === "/api/training/refresh") return json({ runs, look: false, unknown: 0 });
    return json({ models: [], rounds: [], broken: [] });
  }));
});
async function open(hash: string) {
  await act(async () => { location.hash = hash; });
  return render(<DialogSafety value={<button type="button">E-STOP</button>}><Training parts={parseRoute(hash).parts} /></DialogSafety>);
}
const review = async () => userEvent.click(await screen.findByRole("button", { name: "Review cost" }));

test("a paid run needs the shown amount to be confirmed", async () => {
  await open("#/training/new/dataset/id-pencil");
  await review();
  const dialog = await screen.findByRole("dialog");
  expect(to("start")).toHaveLength(0);
  expect(within(dialog).getByRole("button", { name: "E-STOP" })).toBeTruthy();
  await userEvent.click(within(dialog).getByRole("button", { name: "Start, at most $2.00" }));
  await waitFor(() => expect(to("start")).toHaveLength(1));
  const options = { steps: 50_000, batch_size: 8, flavor: "t4-small", minutes: 300 };
  expect(to("start")[0]!.body).toEqual({ dataset: "pencil", dataset_id: "id-pencil", options, approval: "yes-1" });
  await waitFor(() => expect(location.hash).toBe("#/training/run/new"));
});
test("the cost is called the most it can cost", async () => {
  await open("#/training/new/dataset/id-pencil");
  await review();
  const dialog = await screen.findByRole("dialog");
  expect(within(dialog).getByText("At most $2.00")).toBeTruthy();
  for (const text of dialog.textContent!.match(/.{0,12}\$\d/g)!) expect(text.toLowerCase()).toContain("at most");
});
test("two presses start one training", async () => {
  let answer!: (response: Response) => void;
  others["/api/training/start"] = () => new Promise((resolve) => { answer = resolve; });
  await open("#/training/new/dataset/id-pencil");
  await review();
  const start = await screen.findByRole("button", { name: "Start, at most $2.00" });
  await userEvent.dblClick(start);
  expect(to("start")).toHaveLength(1);
  answer(json({ run: run({ id: "new" }) }, 202));
  await waitFor(() => expect(location.hash).toBe("#/training/run/new"));
});
test("a changed price is reviewed again before anything starts", async () => {
  others["/api/training/start"] = () => json({ error: "The price changed", review: true }, 409);
  await open("#/training/new/dataset/id-pencil");
  await review();
  const old = await screen.findByRole("button", { name: "Start, at most $2.00" });
  others["/api/training/preview"] = () => json({ plan: { ...plan, max_usd: "3.10", approval: "yes-2" } });
  await userEvent.click(old);
  expect(await screen.findByRole("button", { name: "Start, at most $3.10" })).toBeTruthy();
  expect(screen.getByText(/Something changed/)).toBeTruthy();
  expect(to("start")).toHaveLength(1);
});
test("without an answer the approval is gone, and the panel says that it may have started", async () => {
  others["/api/training/start"] = () => { throw new TypeError("network"); };
  await open("#/training/new/dataset/id-pencil");
  await review();
  await userEvent.click(await screen.findByRole("button", { name: "Start, at most $2.00" }));
  expect(await screen.findByText(/the training may have started/)).toBeTruthy();
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(to("start")).toHaveLength(1);
});
test("what is said about a paid start is not lost when the page was left", async () => {
  let fail!: (error: Error) => void;
  others["/api/training/start"] = () => new Promise((_, reject) => { fail = reject; });
  const { unmount } = await open("#/training/new/dataset/id-pencil");
  await review();
  await userEvent.click(await screen.findByRole("button", { name: "Start, at most $2.00" }));
  unmount();
  await act(async () => { fail(new TypeError("network")); });
  await waitFor(() => expect(usePanel.getState().notices.map(({ text }) => text).join()).toContain("may have started"));
});
test("losing control closes the question about money for good", async () => {
  await open("#/training/new/dataset/id-pencil");
  await review();
  await screen.findByRole("dialog");
  act(() => usePanel.setState({ status: status({ operator: false as never }) }));
  expect(screen.queryByRole("dialog")).toBeNull();
  act(() => usePanel.setState({ status: status() }));
  expect(screen.queryByRole("dialog")).toBeNull();
});
test("the lengths come from the defaults, and an own one is checked", async () => {
  await open("#/training/new/dataset/id-pencil");
  await userEvent.click(await screen.findByRole("radio", { name: "Quick look" }));
  await review();
  await waitFor(() => expect(to("preview")[0]!.body.options).toMatchObject({ steps: 20_000, minutes: 120 }));
  await userEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Cancel" }));
  await userEvent.click(screen.getByRole("radio", { name: "Custom" }));
  const steps = screen.getByRole("textbox", { name: "Steps" });
  await userEvent.clear(steps);
  await userEvent.type(steps, "900000");
  expect(screen.getByRole<HTMLButtonElement>("button", { name: "Review cost" }).disabled).toBe(true);
});
test("a refused plan tells why and starts nothing", async () => {
  others["/api/training/preview"] = () => json({ error: "It could cost $9, over the limit" }, 409);
  await open("#/training/new/dataset/id-pencil");
  await review();
  expect(await screen.findByText("Not started: It could cost $9, over the limit")).toBeTruthy();
});
test("a dataset that is only here is uploaded first", async () => {
  await open("#/training/new/dataset/id-sim");
  expect(await screen.findByText(/upload it first/)).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Review cost" })).toBeNull();
});
test("a continued training keeps its data and batch size and asks for the new total", async () => {
  await open("#/training/new/resume/m1");
  const total = await screen.findByRole<HTMLInputElement>("textbox", { name: "Total steps" });
  expect(total.value).toBe("51000");
  expect(screen.getByText(/after step 1000 with the same data and batch size 16/)).toBeTruthy();
  await review();
  await waitFor(() => expect(to("preview")).toHaveLength(1));
  expect(to("preview")[0]!.body).toEqual({ parent: "m1", options: { steps: 51_000, flavor: "t4-small", minutes: 300 } });
});
test("a continued training starts from the checkpoint of now, not from the one seen before", async () => {
  useTraining.setState({ now: { id: "m1", commit: "old", finished: false, checkpoint_step: 500, error: "" } });
  let answer!: (response: Response) => void;
  others["/api/training/m1/model"] = () => new Promise((resolve) => { answer = resolve; });
  await open("#/training/new/resume/m1");
  await waitFor(() => expect(useTraining.getState().loaded).toBe(true));
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 50)); });
  expect(screen.queryByRole("button", { name: "Review cost" })).toBeNull();
  await act(async () => { answer(json({ ok: true, model: { id: "m1", commit: "c", finished: true, checkpoint_step: 1000 } })); });
  expect(await screen.findByText(/after step 1000/)).toBeTruthy();
});
test("a short break of the connection keeps what was typed", async () => {
  await open("#/training/new/resume/m1");
  const total = await screen.findByRole("textbox", { name: /Total steps/ });
  await userEvent.clear(total); await userEvent.type(total, "77777");
  act(() => usePanel.setState({ link: "lost" as never }));
  others["/api/training/m1/model"] = () => new Promise(() => undefined);
  act(() => usePanel.setState({ link: "open" }));
  expect(screen.getByRole<HTMLInputElement>("textbox", { name: /Total steps/ }).value).toBe("77777");
});
test("nothing can be changed while the cost is worked out", async () => {
  others["/api/training/preview"] = () => new Promise(() => undefined);
  await open("#/training/new/dataset/id-pencil");
  await userEvent.click(await screen.findByRole("radio", { name: "Custom" }));
  await review();
  for (const field of screen.getAllByRole<HTMLInputElement>("textbox")) expect(field.disabled).toBe(true);
});
test("training on other data needs a dataset", async () => {
  await open("#/training/new/finetune/m1");
  const data = await screen.findByRole("combobox", { name: "Dataset on Hugging Face" });
  expect(screen.getByRole<HTMLButtonElement>("button", { name: "Review cost" }).disabled).toBe(true);
  await userEvent.selectOptions(data, "pencil");
  await review();
  await waitFor(() => expect(to("preview")[0]!.body).toMatchObject({ parent: "m1", dataset: "pencil", dataset_id: "id-pencil" }));
});
test("New training offers uploaded datasets and models", async () => {
  await open("#/training/new");
  expect((await screen.findByRole("link", { name: "pencil" })).getAttribute("href")).toBe("#/training/new/dataset/id-pencil");
  expect(screen.queryByRole("link", { name: "pencil-sim" })).toBeNull();
  expect(screen.getByRole("link", { name: "alice/pencil-act-r1" }).getAttribute("href")).toBe("#/training/model/m1");
});

const fromCard = "#/training/new/dataset/id-pencil/chat-c1-k1";
const cardBody = { dataset: "pencil", dataset_id: "id-pencil", continue_from: null, steps: 40_000, batch_size: null, size: [30, 9000], reason: "Far cubes were missed." };
const withCard = (over: object = {}) => { others["/api/chat/c1"] = () => json({ ok: true, ...chat([kept()], [card({ kind: "training", body: cardBody, ...over })]) }); };
test("the card of a chat fills in the form, and is what is paid for", async () => {
  withCard();
  await open(fromCard);
  expect(await screen.findByText(/From the chat: Far cubes were missed\. Nothing starts before you approve the price\./)).toBeTruthy();
  await review();
  expect(to("preview")[0]!.body).toMatchObject({ dataset_id: "id-pencil", options: { steps: 40_000 } });
  await userEvent.click(await screen.findByRole("button", { name: "Start, at most $2.00" }));
  await waitFor(() => expect(location.hash).toBe("#/training/run/new"));
  expect(to("start")).toHaveLength(1);
  expect(to("start")[0]!.body).toMatchObject({ approval: "yes-1", card: { chat: "c1", id: "k1" } }); // the agent notes it, before anything is paid
});
test("the form says what the card says is good to know first", async () => {
  withCard({ warnings: ["It learns from 50 episodes."] });
  await open(fromCard);
  expect((await screen.findByRole("list", { name: "Good to know first" })).textContent).toBe("It learns from 50 episodes.");
});
test("a card that is no longer open warns of nothing", async () => {
  withCard({ outcome: "declined", warnings: ["It learns from 50 episodes."] });
  await open(fromCard);
  expect(await screen.findByText("This card is no longer open. The form has the usual values.")).toBeTruthy();
  expect(screen.queryByText("It learns from 50 episodes.")).toBeNull();
});
test("a card that was paid for meanwhile starts nothing, and says so", async () => {
  withCard();
  others["/api/training/start"] = () => json({ ok: false, code: "decided", error: "This card was decided already." }, 409);
  await open(fromCard);
  await review();
  await userEvent.click(await screen.findByRole("button", { name: "Start, at most $2.00" }));
  expect(await screen.findByText(/This card was decided already\./)).toBeTruthy();
});
test("a card never fills in the form of something else", async () => {
  withCard();
  const view = await open(fromCard);
  expect(await screen.findByText(/From the chat/)).toBeTruthy();
  view.unmount();
  await open(fromCard.replace("id-pencil", "id-cups"));
  expect(await screen.findByText("This card is no longer open. The form has the usual values.")).toBeTruthy();
});
test.each([["decided", { outcome: "declined" as const }], ["changed", { changed: true }], ["another kind", { kind: "exam" as const }]])("a card that is %s fills in nothing", async (_, over) => {
  withCard(over);
  await open(fromCard);
  expect(await screen.findByText("This card is no longer open. The form has the usual values.")).toBeTruthy();
  await review();
  expect(to("preview")[0]!.body).toMatchObject({ options: { steps: 50_000 } });
});
