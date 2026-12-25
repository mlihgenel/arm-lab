import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, test, vi } from "vitest";
import { resetDatasetsState } from "../../state/datasets";
import { resetJobs } from "../../state/jobs";
import { resetRecording } from "../../state/recording";
import { json, resetPanel } from "../../test/panel";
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
});
