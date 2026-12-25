import { afterEach, describe, expect, test, vi } from "vitest";
import { json, resetPanel } from "../test/panel";
import {
  clearMergeSelection,
  compatibilityHint,
  datasetStatus,
  episodesText,
  loadSummary,
  parseEpisodes,
  resetDatasetsState,
  startMerge,
  toggleMergeSelection,
  useDatasets,
} from "./datasets";
import { resetRecording, useRecording, type Dataset } from "./recording";

const row = (over: Partial<Dataset> = {}): Dataset => ({
  name: "pencil",
  dataset_id: "d1",
  root_kind: "write",
  recording_status: "complete",
  source: "real",
  episodes: 10,
  frames: 300,
  fps: 30,
  cameras: ["front"],
  task: "Pick pencil",
  problems: [],
  warnings: [],
  timing_problems: 0,
  timing_episodes: [],
  linked: false,
  ...over,
});

afterEach(() => {
  resetDatasetsState();
  resetRecording();
  resetPanel();
  vi.restoreAllMocks();
});

describe("datasets state", () => {
  test("selecting two sets asks once and shows the answer", async () => {
    resetPanel({ operator: true });
    useRecording.setState({
      datasets: [
        row({ dataset_id: "d1", name: "pencil" }),
        row({ dataset_id: "d2", name: "pencil-sim", source: "sim", episodes: 20, frames: 600 }),
      ],
    });
    const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(json({
      ok: true,
      plan: {
        ok: true,
        episodes: 30,
        frames: 900,
        bytes: 4000,
        by_source: { real: 10, sim: 20 },
        summary: "67% simulated",
        blockers: [],
        problems: [],
        warnings: [],
        ask: [],
      },
    }));

    toggleMergeSelection("d1");
    expect(fetchMock).not.toHaveBeenCalled();

    toggleMergeSelection("d2");
    expect(fetchMock).toHaveBeenCalledTimes(1);
    await vi.waitFor(() => expect(useDatasets.getState().mergePlan?.episodes).toBe(30));
    expect(useDatasets.getState().mergeChecking).toBe(false);
  });

  test("changing the selection drops the old answer", async () => {
    resetPanel({ operator: true });
    useRecording.setState({
      datasets: [
        row({ dataset_id: "d1", name: "a" }),
        row({ dataset_id: "d2", name: "b" }),
        row({ dataset_id: "d3", name: "c" }),
      ],
    });
    let resolveFirst!: (r: Response) => void;
    const first = new Promise<Response>((resolve) => { resolveFirst = resolve; });
    vi.spyOn(globalThis, "fetch")
      .mockReturnValueOnce(first)
      .mockResolvedValueOnce(json({
        ok: true,
        plan: {
          ok: true,
          episodes: 30,
          frames: 900,
          bytes: 3000,
          by_source: { real: 30 },
          summary: "",
          blockers: [],
          problems: [],
          warnings: [],
          ask: [],
        },
      }));

    toggleMergeSelection("d1");
    toggleMergeSelection("d2"); // starts first request
    toggleMergeSelection("d3"); // supersedes first request

    await vi.waitFor(() => expect(useDatasets.getState().mergePlan?.episodes).toBe(30));

    // Late response from the 2-dataset check arrives after the 3-dataset check finished.
    resolveFirst(json({
      ok: true,
      plan: {
        ok: false,
        episodes: 20,
        frames: 600,
        bytes: 2000,
        by_source: {},
        summary: "",
        blockers: ["stale blocker from earlier selection"],
        problems: [],
        warnings: [],
        ask: [],
      },
    }));
    await Promise.resolve();
    await Promise.resolve();

    expect(useDatasets.getState().mergePlan?.episodes).toBe(30);
    expect(useDatasets.getState().mergePlan?.blockers).toEqual([]);

    clearMergeSelection();
    expect(useDatasets.getState().mergePlan).toBeNull();
  });

  test("stale summary response does not overwrite newer summary", async () => {
    let resolveFirst!: (r: Response) => void;
    const first = new Promise<Response>((resolve) => { resolveFirst = resolve; });
    vi.spyOn(globalThis, "fetch")
      .mockReturnValueOnce(first)
      .mockResolvedValueOnce(json({
        datasets: 2, episodes: 25, seconds: 50, bytes: 4096,
        by_source: { real: 10, sim: 15, mock: 0, unknown: 0 },
        attention: [], tasks: [], pending: 0,
      }));

    const p1 = loadSummary();
    const p2 = loadSummary();
    await p2;
    expect(useDatasets.getState().summary?.bytes).toBe(4096);

    resolveFirst(json({
      datasets: 2, episodes: 25, seconds: 50, bytes: 0,
      by_source: { real: 10, sim: 15, mock: 0, unknown: 0 },
      attention: [], tasks: [], pending: 2,
    }));
    await p1;
    expect(useDatasets.getState().summary?.bytes).toBe(4096);
    expect(useDatasets.getState().summary?.pending).toBe(0);
  });

  test("parses and formats episode ranges and reports compatibility hints", () => {
    expect(parseEpisodes("2, 5-7")).toEqual([1, 4, 5, 6]);
    expect(parseEpisodes("0")).toBeNull();
    expect(episodesText([1, 4, 5, 6])).toBe("2, 5-7");

    const base = row({ fps: 30, cameras: ["front"] });
    expect(compatibilityHint(base, row({ dataset_id: "d2", fps: 20, cameras: ["front"] }))).toBe("fps");
    expect(compatibilityHint(base, row({ dataset_id: "d2", fps: 30, cameras: ["front", "wrist"] }))).toBe("cameras");
    expect(compatibilityHint(base, row({ dataset_id: "d2", fps: 15, cameras: ["wrist"] }))).toBe("both");
    expect(compatibilityHint(base, row({ dataset_id: "d2", fps: 30, cameras: ["front"] }))).toBeNull();

    expect(datasetStatus(row({ revision_status: "uploaded" })).key).toBe("hub");
    expect(datasetStatus(row({ recording_status: "incomplete" })).key).toBe("unfinished");
    expect(datasetStatus(row({ linked: true })).key).toBe("problem");
  });

  test("parseEpisodes rejects unsafe integers, out-of-bounds totals, and oversized lists without hanging", () => {
    expect(parseEpisodes("9007199254740992")).toBeNull();
    expect(parseEpisodes("9007199254740992-9007199254740993")).toBeNull();
    expect(parseEpisodes("1-1000", 10)).toBeNull();
    expect(parseEpisodes("11", 10)).toBeNull();
    expect(parseEpisodes("1-5", 10)).toEqual([0, 1, 2, 3, 4]);
    expect(parseEpisodes("1-600, 601-1200", 2000)).toBeNull();
  });

  test("removing a selected dataset drops stale merge plan and startMerge refuses mismatched IDs", async () => {
    resetPanel({ operator: true });
    const a = row({ dataset_id: "d1", name: "a" });
    const b = row({ dataset_id: "d2", name: "b" });
    const c = row({ dataset_id: "d3", name: "c" });
    useRecording.setState({ datasets: [a, b, c] });

    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({
      ok: true,
      plan: {
        ok: true, episodes: 30, frames: 900, bytes: 3000, by_source: { real: 30 },
        summary: "", blockers: [], problems: [], warnings: [], ask: ["d3"],
      },
    }));

    toggleMergeSelection("d1");
    toggleMergeSelection("d2");
    toggleMergeSelection("d3");
    await vi.waitFor(() => expect(useDatasets.getState().mergePlan?.episodes).toBe(30));

    // Dataset c disappears from the catalog (trashed or removed elsewhere).
    useRecording.setState({ datasets: [a, b] });
    expect(useDatasets.getState().selectedIds).toEqual(["d1", "d2"]);
    expect(useDatasets.getState().mergePlan).toBeNull();
    expect(useDatasets.getState().mergeAsked).toEqual([]);

    // Even if someone forces a stale mergePlan in state for a different set, startMerge must refuse.
    const callsBefore = fetchMock.mock.calls.length;
    useDatasets.setState({
      mergePlan: {
        ok: true, episodes: 30, frames: 900, bytes: 3000, by_source: { real: 30 },
        summary: "", blockers: [], problems: [], warnings: [], ask: [],
      },
    });
    await expect(startMerge("combined")).rejects.toThrow();
    expect(fetchMock).toHaveBeenCalledTimes(callsBefore);
  });

  test("a selected dataset that lost episodes is checked again, and news about the Hub changes nothing", async () => {
    resetPanel({ operator: true });
    const [a, b] = [row({ dataset_id: "d1", name: "a", episodes: 10 }), row({ dataset_id: "d2", name: "b", episodes: 20 })];
    useRecording.setState({ datasets: [a, b] });
    let episodes = 30;
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({
      ok: true,
      plan: { ok: true, episodes, frames: 900, bytes: 3000, by_source: { real: episodes }, summary: "", blockers: [], problems: [], warnings: [], ask: [] },
    }));
    toggleMergeSelection("d1");
    toggleMergeSelection("d2");
    await vi.waitFor(() => expect(useDatasets.getState().mergePlan?.episodes).toBe(30));

    const calls = fetchMock.mock.calls.length;
    useRecording.setState({ datasets: [{ ...a, hub_state: { state: "same", checked_at: "" } as never }, { ...b }] });
    expect(useDatasets.getState().mergePlan?.episodes).toBe(30);
    expect(fetchMock).toHaveBeenCalledTimes(calls);

    episodes = 28;
    useRecording.setState({ datasets: [{ ...a, episodes: 8 }, b] });
    expect(useDatasets.getState().mergePlan).toBeNull();
    expect(useDatasets.getState().selectedIds).toEqual(["d1", "d2"]);
    await vi.waitFor(() => expect(useDatasets.getState().mergePlan?.episodes).toBe(28));
  });
});
