import { act, cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, test, vi } from "vitest";
import { resetDatasetsState, setListOpen, startMerge, useDatasets } from "../../state/datasets";
import { tellsItself, watchFinishedJobs } from "../../state/jobNews";
import { loadJobs, resetJobs, useJobs } from "../../state/jobs";
import { usePanel } from "../../state/panel";
import { resetRecording, useRecording, type Dataset } from "../../state/recording";
import { json, resetPanel, status } from "../../test/panel";
import { mockBaseApi, renderDatasets } from "./fixtures";

afterEach(() => {
  cleanup();
  resetDatasetsState();
  resetJobs();
  resetRecording();
  resetPanel();
  location.hash = "";
  vi.restoreAllMocks();
});

describe("Datasets list and merge", () => {
  test("selecting two sets asks once and shows the answer", async () => {
    resetPanel({ operator: true });
    let mergeCalls = 0;
    mockBaseApi((url) => {
      if (url === "/api/datasets/merge/check") {
        mergeCalls++;
        return json({
          ok: true,
          plan: {
            ok: true, episodes: 90, frames: 27000, bytes: 12000,
            by_source: { real: 30, sim: 60 }, summary: "67% simulated",
            blockers: [], problems: [],
            warnings: ["Calibration differs between pencil and pencil-sim"], ask: [],
          },
        });
      }
      return null;
    });

    renderDatasets();
    await screen.findByText("What we have");

    fireEvent.click(screen.getByLabelText("Select pencil to merge"));
    expect(mergeCalls).toBe(0);
    expect(screen.getByText("Different fps and cameras")).toBeTruthy();

    fireEvent.click(screen.getByLabelText("Select pencil-sim to merge"));
    await waitFor(() => expect(mergeCalls).toBe(1));
    expect(await screen.findByText(/Yes\. 90 episodes, 67% simulated\./)).toBeTruthy();
    expect(screen.getByText(/Calibration differs/)).toBeTruthy();
  });

  test("the list is read when a change of the device is over, not while the agent has none", async () => {
    resetPanel({ operator: true, transitioning: true, generation: 2 });
    mockBaseApi(() => null);
    renderDatasets();
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 20)); });
    expect(vi.mocked(fetch).mock.calls.map(([path]) => path)).not.toContain("/api/datasets");
    act(() => usePanel.setState({ status: status({ generation: 2 }) }));
    expect(await screen.findByLabelText("Select pencil to merge")).toBeTruthy();
  });

  test("changing the selection drops the old answer", async () => {
    resetPanel({ operator: true });
    let resolveFirst!: (r: Response) => void;
    const first = new Promise<Response>((resolve) => { resolveFirst = resolve; });
    let calls = 0;
    mockBaseApi((url) => {
      if (url === "/api/datasets/merge/check") {
        calls++;
        if (calls === 1) return first;
        return json({
          ok: true,
          plan: {
            ok: true, episodes: 110, frames: 31000, bytes: 15000,
            by_source: { real: 30, sim: 80 }, summary: "73% simulated",
            blockers: [], problems: [], warnings: [], ask: [],
          },
        });
      }
      return null;
    });

    renderDatasets();
    await screen.findByLabelText("Select pencil to merge");
    fireEvent.click(screen.getByLabelText("Select pencil to merge"));
    fireEvent.click(screen.getByLabelText("Select pencil-sim to merge"));
    fireEvent.click(screen.getByLabelText("Select cube-hd to merge"));

    expect(await screen.findByText(/Yes\. 110 episodes, 73% simulated\./)).toBeTruthy();

    resolveFirst(json({
      ok: true,
      plan: {
        ok: false, episodes: 90, frames: 27000, bytes: 12000, by_source: {}, summary: "",
        blockers: ["stale blocker should never appear"], problems: [], warnings: [], ask: [],
      },
    }));
    await new Promise((r) => setTimeout(r, 20));
    expect(screen.queryByText(/stale blocker should never appear/)).toBeNull();
    expect(screen.getByText(/Yes\. 110 episodes, 73% simulated\./)).toBeTruthy();
  });

  test("blockers say which sets differ", async () => {
    resetPanel({ operator: true });
    mockBaseApi((url) => {
      if (url === "/api/datasets/merge/check") {
        return json({
          ok: true,
          plan: {
            ok: false, episodes: 50, frames: 13000, bytes: 8000,
            by_source: { real: 30, sim: 20 }, summary: "",
            blockers: ["front records 640x480 in pencil and 1280x720 in cube-hd"],
            problems: [], warnings: ["2 duplicate episodes"], ask: [],
          },
        });
      }
      return null;
    });

    renderDatasets();
    await screen.findByLabelText("Select pencil to merge");
    fireEvent.click(screen.getByLabelText("Select pencil to merge"));
    fireEvent.click(screen.getByLabelText("Select cube-hd to merge"));

    expect(await screen.findByText(/No: front records 640x480 in pencil and 1280x720 in cube-hd/)).toBeTruthy();
    expect(screen.getByText("2 duplicate episodes")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Merge…" })).toBeDisabled();
  });

  test("summary attention button, task tags, search, and sort filter the table", async () => {
    resetPanel({ operator: true });
    mockBaseApi();
    renderDatasets();
    await screen.findByText("What we have");

    fireEvent.click(screen.getByRole("button", { name: /2 need a look/ }));
    expect(screen.queryByRole("link", { name: "pencil-sim" })).toBeNull();
    expect(screen.getByRole("link", { name: "cube-hd" })).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Clear filters" }));
    fireEvent.click(screen.getByRole("button", { name: /Stack cubes/ }));
    expect(screen.queryByRole("link", { name: "pencil" })).toBeNull();
    expect(screen.getByRole("link", { name: "cube-hd" })).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Clear filters" }));
    fireEvent.change(screen.getByLabelText("Sort datasets"), { target: { value: "episodes" } });
    const links = screen.getAllByRole("link").map((el) => el.textContent);
    expect(links).toEqual(["pencil-sim", "pencil", "cube-hd"]);
  });

  test("summary refreshes periodically while open and reloads when a job finishes", async () => {
    vi.useFakeTimers();
    try {
      resetPanel({ operator: true });
      let summaryCalls = 0;
      let datasetCalls = 0;
      let jobState = "running";
      mockBaseApi((url) => {
        if (url === "/api/datasets/summary") { summaryCalls++; return null; }
        if (url === "/api/datasets") { datasetCalls++; return null; }
        if (url === "/api/jobs") {
          return json({
            ok: true,
            jobs: [{ id: "del-1", kind: "delete_episodes", dataset: "pencil", state: jobState, progress: 0.5, phase: "writing", message: null }],
          });
        }
        return null;
      });

      renderDatasets();
      await vi.waitFor(() => expect(summaryCalls).toBe(1));
      const initialDatasets = datasetCalls;

      // Job finishes on the next poll -> list and summary refresh automatically.
      jobState = "done";
      await vi.advanceTimersByTimeAsync(2100);
      await vi.waitFor(() => expect(datasetCalls).toBeGreaterThan(initialDatasets));
      const afterJobSummary = summaryCalls;

      // Later both are read again, so the totals and the table never disagree.
      const afterJobDatasets = datasetCalls;
      await vi.advanceTimersByTimeAsync(60_500);
      await vi.waitFor(() => expect(summaryCalls).toBeGreaterThan(afterJobSummary));
      expect(datasetCalls).toBeGreaterThan(afterJobDatasets);
    } finally {
      vi.useRealTimers();
    }
  });

  test.each([
    ["is removed", (rows: Dataset[]) => rows.filter((d) => d.dataset_id !== "id-cube")],
    ["loses episodes", (rows: Dataset[]) => rows.map((d) => (d.dataset_id === "id-cube" ? { ...d, episodes: 1 } : d))],
  ])("an open merge confirmation closes for good when a selected dataset %s", async (_what, change) => {
    resetPanel({ operator: true });
    let episodes = 110;
    mockBaseApi((url) => (
      url === "/api/datasets/merge/check"
        ? json({
          ok: true,
          plan: {
            ok: true, episodes, frames: 31000, bytes: 15000, by_source: { real: 30, sim: 80 }, summary: "73% simulated",
            blockers: [], problems: [], warnings: [], ask: [],
          },
        })
        : null
    ));

    renderDatasets();
    await screen.findByLabelText("Select pencil to merge");
    for (const name of ["pencil", "pencil-sim", "cube-hd"]) fireEvent.click(screen.getByLabelText(`Select ${name} to merge`));
    await screen.findByText(/Yes\. 110 episodes/);
    fireEvent.click(screen.getByRole("button", { name: "Merge…" }));
    expect(screen.getByRole("dialog")).toBeTruthy();

    episodes = 91;
    act(() => useRecording.setState((s) => ({ datasets: change(s.datasets) })));
    expect(screen.queryByRole("dialog")).toBeNull();
    await screen.findByText(/Yes\. 91 episodes/);
    expect(screen.queryByText(/Yes\. 110 episodes/)).toBeNull();
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  test("the page tells itself that a merge is done; nobody else says it again", async () => {
    mockBaseApi();
    useDatasets.setState({ mergeJobId: "m1", mergeJobName: "both" });
    const { unmount } = renderDatasets();
    await screen.findByLabelText("Select pencil to merge");
    expect(tellsItself.get("m1")).toBe("done");
    unmount();
    expect(tellsItself.has("m1")).toBe(false);
  });

  test("a merge whose end was told on another page is not told again, and does not move the page", async () => {
    let state = "running";
    mockBaseApi((url) => (url === "/api/jobs" ? json({ ok: true, jobs: [{ id: "m1", kind: "merge_datasets", dataset: "pencil", state, progress: null, phase: null, message: null }] }) : null));
    const off = watchFinishedJobs();
    useDatasets.setState({ mergeJobId: "m1", mergeJobName: "pencil" });
    location.hash = "#/operate";
    await loadJobs();
    state = "done";
    await loadJobs();
    location.hash = "#/datasets";
    renderDatasets();
    await screen.findByLabelText("Select pencil to merge");
    await waitFor(() => expect(useDatasets.getState().mergeJobId).toBeNull());
    await act(async () => { await new Promise((done) => setTimeout(done, 20)); });
    off();
    expect(usePanel.getState().notices.map(({ text }) => text)).toEqual(["Merge datasets finished: pencil"]);
    expect(location.hash).toBe("#/datasets");
  });

  test("a merge that was seen to end on Activity is not told again", async () => {
    let state = "running";
    mockBaseApi((url) => (url === "/api/jobs" ? json({ ok: true, jobs: [{ id: "m2", kind: "merge_datasets", dataset: "pencil", state, progress: null, phase: null, message: null }] }) : null));
    const off = watchFinishedJobs();
    useDatasets.setState({ mergeJobId: "m2", mergeJobName: "pencil" });
    location.hash = "#/activity";
    await loadJobs();
    state = "done";
    await loadJobs();
    location.hash = "#/datasets";
    renderDatasets();
    await waitFor(() => expect(useDatasets.getState().mergeJobId).toBeNull());
    await act(async () => { await new Promise((done) => setTimeout(done, 20)); });
    off();
    expect(usePanel.getState().notices).toEqual([]);
    expect(location.hash).toBe("#/datasets");
  });

  test("a merge that ends at once still opens the new dataset", async () => {
    let started = false;
    mockBaseApi((url, options) => {
      if (url !== "/api/jobs") return null;
      if (options?.method === "POST") { started = true; return json({ ok: true, id: "m3" }, 202); }
      return json({ ok: true, jobs: started ? [{ id: "m3", kind: "merge_datasets", dataset: "pencil", state: "done", progress: 1, phase: null, message: null }] : [] });
    });
    location.hash = "#/datasets";
    await loadJobs();
    const off = watchFinishedJobs();
    await loadJobs();
    renderDatasets();
    await screen.findByLabelText("Select pencil to merge");
    // The list of jobs can come before the page is drawn again: here it always does.
    const done = { id: "m3", kind: "merge_datasets", dataset: "pencil", state: "done", progress: 1, phase: null, message: null };
    const soon = useDatasets.subscribe(({ mergeJobId }, before) => { if (mergeJobId === "m3" && !before.mergeJobId) useJobs.setState({ jobs: [done as never] }); });
    await act(async () => {
      useDatasets.setState({ selectedIds: ["id-pencil", "id-cube"], mergePlanIds: ["id-pencil", "id-cube"], mergeSources: { "id-pencil": "real", "id-cube": "real" }, mergePlan: { ok: true, episodes: 1, frames: 1, bytes: 1, by_source: { real: 1 }, summary: "", blockers: [], problems: [], warnings: [], ask: [] } });
      await startMerge("pencil");
    });
    await waitFor(() => expect(location.hash).toBe("#/datasets/id-pencil"));
    off(); soon();
    expect(usePanel.getState().notices.map(({ source }) => source)).toEqual(["merge"]);
  });

  test("a merge whose answer comes on another page is told there", async () => {
    let answer: (response: Response) => void = () => {};
    let state = "running";
    mockBaseApi((url, options) => {
      if (url !== "/api/jobs") return null;
      if (options?.method === "POST") return new Promise<Response>((resolve) => { answer = resolve; });
      return json({ ok: true, jobs: [{ id: "m4", kind: "merge_datasets", dataset: "pencil", state, progress: null, phase: null, message: null }] });
    });
    location.hash = "#/datasets";
    const off = watchFinishedJobs();
    await loadJobs();
    const page = renderDatasets();
    await screen.findByLabelText("Select pencil to merge");
    act(() => useDatasets.setState({ selectedIds: ["id-pencil", "id-cube"], mergePlanIds: ["id-pencil", "id-cube"], mergeSources: { "id-pencil": "real", "id-cube": "real" }, mergePlan: { ok: true, episodes: 1, frames: 1, bytes: 1, by_source: { real: 1 }, summary: "", blockers: [], problems: [], warnings: [], ask: [] } }));
    const started = startMerge("pencil");
    location.hash = "#/datasets/id-pencil/episodes/1"; // still under Datasets, but the list is closed
    page.unmount();
    answer(json({ ok: true, id: "m4" }, 202));
    await started;
    state = "done";
    await loadJobs();
    off();
    expect(usePanel.getState().notices.map(({ source }) => source)).toEqual(["job m4"]);
  });

  test("a merge that began just as the list was closed is told as a message", async () => {
    const off = watchFinishedJobs();
    setListOpen(true);
    useDatasets.setState({ mergeJobId: "m5" });
    tellsItself.set("m5", "done"); // as the start of a merge does, before the page is drawn again
    setListOpen(false);
    const job = { id: "m5", kind: "merge_datasets", dataset: "pencil", state: "running" };
    act(() => useJobs.setState({ jobs: [job as never], jobsLoaded: true }));
    act(() => useJobs.setState({ jobs: [{ ...job, state: "done" } as never] }));
    off();
    expect(usePanel.getState().notices.map(({ source }) => source)).toEqual(["job m5"]);
  });

  test("jobs that ended before the page was opened do not load the list again", async () => {
    resetPanel({ operator: true });
    let lists = 0;
    let asked = 0;
    mockBaseApi((url) => {
      if (url === "/api/datasets") lists++;
      if (url !== "/api/jobs") return null;
      asked++;
      return json({ ok: true, jobs: [{ id: "old", kind: "hub_push", dataset: "pencil", state: "done", progress: 1, phase: null, message: null }] });
    });
    renderDatasets();
    await screen.findByLabelText("Select pencil to merge");
    await waitFor(() => expect(asked).toBe(1));
    await new Promise((r) => setTimeout(r, 30));
    expect(lists).toBe(1);
  });
});
