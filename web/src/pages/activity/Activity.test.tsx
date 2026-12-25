import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test, vi } from "vitest";
import { parseRoute } from "../../routes";
import { Rail } from "../../shell/Rail";
import { recordEvent, resetEvents } from "../../state/events";
import { loadJobs, resetJobs, useJobs, type JobRow } from "../../state/jobs";
import { usePanel } from "../../state/panel";
import { loadTraining, resetTraining, useTraining, type Run } from "../../state/training";
import { json, resetPanel } from "../../test/panel";
import { run } from "../../test/training";
import { DialogSafety } from "../../ui";
import Activity from "./Activity";
import { Log } from "./Log";

let jobs: JobRow[];
let runs: Run[];
let logs: Record<string, () => Promise<Response>>;
let cancelReply: () => Promise<Response>;
let listReply: (() => Promise<Response>) | null;
let sent: string[];

const job = (over: Partial<JobRow> = {}): JobRow => ({
  id: "j1",
  kind: "hub_push",
  dataset: "pencil",
  state: "running",
  progress: 0.42,
  phase: "uploading files",
  message: null,
  revision: null,
  dataset_id: "d1",
  sources: null,
  created_at: "2026-12-25T10:00:00",
  ...over,
});

beforeEach(() => {
  resetPanel({});
  resetJobs();
  resetTraining();
  resetEvents();
  jobs = [job()];
  runs = [];
  logs = {};
  listReply = null;
  sent = [];
  cancelReply = async () => json({ ok: true }, 202);
  vi.stubGlobal("fetch", vi.fn(async (path: string, options?: RequestInit) => {
    if (options?.method === "POST") sent.push(path);
    if (path === "/api/jobs") {
      if (listReply) return listReply();
      return json({ ok: true, jobs });
    }
    if (path === "/api/training") return json({ runs, look: false, unknown: 0 });
    const logId = /^\/api\/jobs\/([^/]+)\/log$/.exec(path)?.[1];
    if (logId) {
      if (logs[logId]) return logs[logId]!();
      return json({ ok: true, log: `output for ${logId}` });
    }
    if (/^\/api\/jobs\/[^/]+\/cancel$/.test(path)) return cancelReply();
    return json({ error: `unexpected ${path}` }, 404);
  }));
});

async function open(hash = "#/activity") {
  await act(async () => { location.hash = hash; });
  return render(
    <DialogSafety value={<button type="button">E-STOP</button>}>
      <Activity parts={parseRoute(hash).parts} />
    </DialogSafety>,
  );
}

test("a cancelled job says what it left behind", async () => {
  jobs = [
    job({ id: "c1", kind: "delete_episodes", dataset: "pencil", state: "cancelled", progress: null, phase: null, message: "Cancelled by user" }),
    job({ id: "c2", kind: "sim_generate", dataset: "sim-box", state: "cancelled", progress: null, phase: null }),
    job({ id: "c3", kind: "hub_push", dataset: "pencil", state: "cancelled", progress: null, phase: null }),
    job({ id: "c4", kind: "ssh_send", dataset: "pencil", state: "cancelled", progress: null, phase: null }),
    job({ id: "c5", kind: "pull_model", dataset: "pencil-act", state: "cancelled", progress: null, phase: null }),
    job({ id: "c6", kind: "sim_generate", dataset: "sim-lost", state: "lost", progress: null, phase: null }),
  ];

  const { rerender } = await open("#/activity/c1");
  expect(await screen.findByText(/original data was not changed/i)).toBeTruthy();

  // it closes its dataset when it is asked to stop: only one that crashed has to be repaired
  rerender(<DialogSafety value={<button type="button">E-STOP</button>}><Activity parts={["c2"]} /></DialogSafety>);
  expect(await screen.findByText(/saved before that are kept/i)).toBeTruthy();
  expect(screen.queryByText(/armlab dataset repair/i)).toBeNull();

  rerender(<DialogSafety value={<button type="button">E-STOP</button>}><Activity parts={["c3"]} /></DialogSafety>);
  expect(await screen.findByText(/already uploaded to Hugging Face may remain/i)).toBeTruthy();

  rerender(<DialogSafety value={<button type="button">E-STOP</button>}><Activity parts={["c4"]} /></DialogSafety>);
  expect(await screen.findByText(/already copied to the remote computer may remain/i)).toBeTruthy();

  rerender(<DialogSafety value={<button type="button">E-STOP</button>}><Activity parts={["c5"]} /></DialogSafety>);
  expect(await screen.findByText(/incomplete download was not activated/i)).toBeTruthy();

  rerender(<DialogSafety value={<button type="button">E-STOP</button>}><Activity parts={["c6"]} /></DialogSafety>);
  expect(await screen.findByText(/armlab dataset repair/i)).toBeTruthy();
});

test("a late log response for an earlier job does not overwrite the selected job log", async () => {
  jobs = [
    job({ id: "slow", dataset: "first-ds" }),
    job({ id: "fast", dataset: "second-ds" }),
  ];
  let resolveSlow!: (r: Response) => void;
  logs.slow = () => new Promise<Response>((resolve) => { resolveSlow = resolve; });
  logs.fast = async () => json({ ok: true, log: "fresh log for fast" });

  const { rerender } = await open("#/activity/slow");
  await waitFor(() => expect(resolveSlow).toBeTypeOf("function"));

  rerender(<DialogSafety value={<button type="button">E-STOP</button>}><Activity parts={["fast"]} /></DialogSafety>);
  expect(await screen.findByText("fresh log for fast")).toBeTruthy();

  await act(async () => {
    resolveSlow(json({ ok: true, log: "STALE log from slow" }));
  });
  expect(screen.getByText("fresh log for fast")).toBeTruthy();
  expect(screen.queryByText(/STALE log from slow/)).toBeNull();
});

test("a late log response on refresh does not overwrite newer log output for the same job", async () => {
  jobs = [job({ id: "same", state: "running", progress: 0.2, phase: "step 1" })];
  let resolveFirst!: (r: Response) => void;
  let calls = 0;
  logs.same = () => {
    calls += 1;
    if (calls === 1) return new Promise<Response>((resolve) => { resolveFirst = resolve; });
    return Promise.resolve(json({ ok: true, log: "newer refresh log" }));
  };

  await open("#/activity/same");
  await waitFor(() => expect(resolveFirst).toBeTypeOf("function"));

  act(() => {
    useJobs.setState({ jobs: [job({ id: "same", state: "running", progress: 0.6, phase: "step 2" })] });
  });
  expect(await screen.findByText("newer refresh log")).toBeTruthy();

  await act(async () => {
    resolveFirst(json({ ok: true, log: "OLDER slow log" }));
  });
  expect(screen.getByText("newer refresh log")).toBeTruthy();
  expect(screen.queryByText(/OLDER slow log/)).toBeNull();
});

test("a viewer tab cannot cancel a running job", async () => {
  resetPanel({ operator: false });
  await open("#/activity/j1");
  const cancelBtn = await screen.findByRole("button", { name: "Cancel job" });
  expect((cancelBtn as HTMLButtonElement).disabled).toBe(true);
  expect(screen.getAllByText(/Take control first/i).length).toBeGreaterThan(0);
  await userEvent.click(cancelBtn);
  expect(sent).toEqual([]);
});

test("empty and failed job lists show clear states and allow retry", async () => {
  jobs = [];
  const first = await open("#/activity");
  expect(await screen.findByText(/Uploads, copies and other background work show up here/i)).toBeTruthy();
  first.unmount();

  listReply = async () => json({ error: "boom" }, 500);
  resetJobs();
  await open("#/activity");
  expect(await screen.findByText(/Could not read the list of background work/i)).toBeTruthy();

  listReply = null;
  jobs = [job({ id: "recovered", dataset: "cube" })];
  await userEvent.click(screen.getByRole("button", { name: "Try again" }));
  expect(await screen.findByRole("link", { name: /cube/i })).toBeTruthy();
});

test("lost connection disables cancel and explains why", async () => {
  usePanel.setState({ link: "lost" });
  useJobs.setState({ jobs: [job()], jobsLoaded: true, jobsError: false });
  await open("#/activity/j1");
  const cancelBtn = await screen.findByRole("button", { name: "Cancel job" });
  expect((cancelBtn as HTMLButtonElement).disabled).toBe(true);
  expect(screen.getByText(/Waiting for the connection to the agent/i)).toBeTruthy();
});

test("cancelling a job asks first in a dialog with E-STOP and shows refusal errors", async () => {
  cancelReply = async () => json({ error: "job already finished" }, 409);
  await open("#/activity/j1");
  await userEvent.click(await screen.findByRole("button", { name: "Cancel job" }));
  const dialog = screen.getByRole("dialog");
  expect(within(dialog).getByRole("button", { name: "E-STOP" })).toBeTruthy();
  expect(sent).toEqual([]);

  await userEvent.click(within(dialog).getByRole("button", { name: "Cancel job" }));
  await waitFor(() => expect(sent).toEqual(["/api/jobs/j1/cancel"]));
  expect(await screen.findByText(/Could not cancel: job already finished/i)).toBeTruthy();
});

test("open the dataset links and active paid trainings link to Training", async () => {
  runs = [run({ id: "tr1", dataset: "pencil-act", state: "running" })];
  jobs = [
    job({ id: "done-merge", kind: "merge_datasets", dataset: "merged", state: "done", progress: 1, sources: ["a", "b"], dataset_id: null }),
    job({ id: "done-push", kind: "hub_push", dataset: "pencil", state: "done", progress: 1, dataset_id: "d1", revision: "abcdef1234567890abcdef1234567890abcdef12" }),
  ];

  const { rerender } = await open("#/activity/done-merge");
  const trainLink = await screen.findByRole("link", { name: /Open Training/i });
  expect(trainLink.getAttribute("href")).toBe("#/training");
  const openDs = await screen.findByRole("link", { name: /Open the dataset/i });
  expect(openDs.getAttribute("href")).toBe("#/datasets/merged");
  expect(screen.getByText(/a, b/)).toBeTruthy();

  rerender(<DialogSafety value={<button type="button">E-STOP</button>}><Activity parts={["done-push"]} /></DialogSafety>);
  const openPush = await screen.findByRole("link", { name: /Open the dataset/i });
  expect(openPush.getAttribute("href")).toBe("#/datasets/id:d1");
  expect(screen.getByText("abcdef1")).toBeTruthy();
});

test("history shares the session event log and makes clear it is not a permanent audit log", async () => {
  recordEvent("Command: connect");
  recordEvent("Connect the arm first.", true);
  await open("#/activity/history");
  expect(await screen.findByText(/not a permanent audit log/i)).toBeTruthy();
  expect(screen.getByText("Command: connect")).toBeTruthy();
  expect(screen.getByText("Connect the arm first.")).toBeTruthy();

  await userEvent.click(screen.getByRole("radio", { name: "Problems" }));
  expect(screen.queryByText("Command: connect")).toBeNull();
  expect(screen.getByText("Connect the arm first.")).toBeTruthy();

  await userEvent.click(screen.getByRole("button", { name: "Clear" }));
  expect(await screen.findByText(/No problems recorded in this session/i)).toBeTruthy();
});

test("Rail shows active job count badge on Activity icon", () => {
  useJobs.setState({
    jobs: [
      job({ id: "r1", state: "running" }),
      job({ id: "q1", state: "queued" }),
      job({ id: "d1", state: "done" }),
    ],
    jobsLoaded: true,
    jobsError: false,
  });
  const { rerender } = render(<Rail page="operate" />);
  const link = screen.getByRole("link", { name: /Activity/i });
  expect(link.textContent).toContain("2");

  useJobs.setState({ jobs: [job({ id: "d1", state: "done" })], jobsLoaded: true, jobsError: false });
  rerender(<Rail page="operate" />);
  expect(screen.getByRole("link", { name: /Activity/i }).textContent).not.toContain("1");
});

test("the log of a running job is read again with every new list, also when its progress stays the same", async () => {
  let line = "first line";
  logs.j1 = async () => json({ ok: true, log: line });
  await open("#/activity/j1");
  expect(await screen.findByText("first line")).toBeTruthy();
  line = "second line";
  await act(async () => { await loadJobs(); });
  expect(await screen.findByText("second line")).toBeTruthy();
});

test("a log that answers slower than the list is read is shown all the same", async () => {
  const answers: ((r: Response) => void)[] = [];
  logs.j1 = () => new Promise<Response>((resolve) => { answers.push(resolve); });
  await open("#/activity/j1");
  await waitFor(() => expect(answers.length).toBeGreaterThan(0));
  await act(async () => { await loadJobs(); });
  await act(async () => { answers[0]!(json({ ok: true, log: "slow but good" })); });
  expect(screen.getByText("slow but good")).toBeTruthy();
});

test("a failed reading of the log keeps the text that is there", async () => {
  await open("#/activity/j1");
  expect(await screen.findByText("output for j1")).toBeTruthy();
  logs.j1 = async () => json({ error: "boom" }, 500);
  await act(async () => { await loadJobs(); });
  expect(await screen.findByText(/Could not read the output/)).toBeTruthy();
  expect(screen.getByText("output for j1")).toBeTruthy();
});

test("a new job does not take the place of the one that is looked at", async () => {
  await open("#/activity");
  expect(await screen.findByText("output for j1")).toBeTruthy();
  await userEvent.click(screen.getByRole("button", { name: "Cancel job" }));
  jobs = [job({ id: "j2", kind: "ssh_send", dataset: "cube" }), job()];
  await act(async () => { await loadJobs(); });
  expect(screen.getByRole("dialog").textContent).toContain("Upload to Hugging Face · pencil");
  await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Cancel job" }));
  await waitFor(() => expect(sent).toEqual(["/api/jobs/j1/cancel"]));
});

test("the question says what a cancel would do, not what one did", async () => {
  jobs = [job({ kind: "import_hub" })];
  await open("#/activity");
  await userEvent.click(await screen.findByRole("button", { name: "Cancel job" }));
  expect(within(screen.getByRole("dialog")).getByText(/will be removed/)).toBeTruthy();
});

test("a late list of the trainings does not replace a newer one", async () => {
  let late!: (r: Response) => void;
  const normal = vi.mocked(fetch).getMockImplementation()!;
  vi.mocked(fetch).mockImplementation((path, options) => (path === "/api/training"
    ? new Promise<Response>((resolve) => { late = resolve; }) : normal(path, options)));
  await open("#/activity");
  await waitFor(() => expect(late).toBeTypeOf("function"));
  const old = late;
  void loadTraining(false);
  await act(async () => { late(json({ runs: [run({ id: "new", state: "done" })], look: false, unknown: 0 })); });
  await act(async () => { old(json({ runs: [run({ id: "old", state: "running" })], look: false, unknown: 0 })); });
  expect(useTraining.getState().runs.map(({ id }) => id)).toEqual(["new"]);
});

test("the end of the log stays in sight until somebody scrolls up", () => {
  const { rerender } = render(<Log>one</Log>);
  const box = screen.getByLabelText("Log");
  Object.defineProperties(box, { scrollHeight: { value: 900, configurable: true }, clientHeight: { value: 300 } });
  rerender(<Log>two</Log>);
  expect(box.scrollTop).toBe(900);
  box.scrollTop = 100;
  fireEvent.scroll(box);
  rerender(<Log>three</Log>);
  expect(box.scrollTop).toBe(100);
});

test.each(["merge_datasets", "delete_episodes"])("a cancelled %s says that its unfinished copy stays", async (kind) => {
  jobs = [job({ kind })];
  await open("#/activity");
  await userEvent.click(await screen.findByRole("button", { name: "Cancel job" }));
  expect(within(screen.getByRole("dialog")).getByText(/hidden folder/)).toBeTruthy();
  expect(within(screen.getByRole("dialog")).queryByText(/removed/)).toBeNull();
  jobs = [job({ kind, state: "cancelled" })];
  await act(async () => { await loadJobs(); });
  expect(await screen.findByText(/hidden folder/)).toBeTruthy();
});
