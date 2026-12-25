import { render } from "@testing-library/react";
import { vi } from "vitest";
import type { Dataset } from "../../state/recording";
import { json } from "../../test/panel";
import { DialogSafety } from "../../ui";
import Datasets from "./Datasets";

export const sampleDatasets: Dataset[] = [
  {
    name: "pencil",
    dataset_id: "id-pencil",
    root_kind: "write",
    recording_status: "complete",
    source: "real",
    episodes: 30,
    frames: 9000,
    fps: 30,
    cameras: ["front"],
    task: "Pick up the pencil",
    created_at: "2026-12-20T10:00:00",
    path: "/data/pencil",
    problems: [],
    warnings: [],
    timing_problems: 1,
    timing_episodes: [{ index: 2, frames: 280, dup_frames: 3, missing: 20 }],
    hub: "https://huggingface.co/datasets/alice/pencil",
    hub_revision: "abcdef1234567890abcdef1234567890abcdef12",
    revision_status: "uploaded",
    hub_state: { state: "hub_verified", checked_at: "2026-12-20T12:00:00" },
    calibration_ok: true,
    linked: false,
  },
  {
    name: "pencil-sim",
    dataset_id: "id-sim",
    root_kind: "write",
    recording_status: "complete",
    source: "sim",
    sim_scene: "pencil",
    episodes: 60,
    frames: 18000,
    fps: 30,
    cameras: ["front"],
    task: "Pick up the pencil",
    created_at: "2026-12-21T10:00:00",
    path: "/data/pencil-sim",
    problems: [],
    warnings: [],
    timing_problems: 0,
    timing_episodes: [],
    successes: { known: 60, in_bin: 54 },
    hub: null,
    hub_revision: null,
    revision_status: "unverified",
    hub_state: null,
    calibration_ok: null,
    linked: false,
  },
  {
    name: "cube-hd",
    dataset_id: "id-cube",
    root_kind: "write",
    recording_status: "complete",
    source: "sim",
    sim_scene: "cube",
    episodes: 20,
    frames: 4000,
    fps: 20,
    cameras: ["front", "wrist"],
    task: "Stack cubes",
    created_at: "2026-12-22T10:00:00",
    path: "/data/cube-hd",
    problems: [],
    warnings: ["Episode 4: arm stayed still"],
    timing_problems: 0,
    timing_episodes: [],
    hub: null,
    hub_revision: null,
    revision_status: "unverified",
    hub_state: null,
    calibration_ok: false,
    linked: false,
  },
];

export const sampleSummary = {
  datasets: 3,
  episodes: 110,
  seconds: 1100,
  bytes: 4_200_000_000,
  by_source: { real: 30, sim: 80, mock: 0, unknown: 0 },
  attention: ["id-pencil", "id-cube"],
  tasks: [
    { text: "Pick up the pencil", episodes: 90 },
    { text: "Stack cubes", episodes: 20 },
  ],
  pending: 0,
};

export function renderDatasets(open?: string, remove?: string) {
  return render(
    <DialogSafety value={<button type="button">E-STOP</button>}>
      <Datasets open={open} remove={remove} />
    </DialogSafety>,
  );
}

export function mockBaseApi(extra?: (url: string, init?: RequestInit) => Response | Promise<Response> | null) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
    if (extra) {
      const handled = extra(url, init);
      if (handled) return handled;
    }
    if (url === "/api/datasets") return json({ datasets: sampleDatasets });
    if (url === "/api/datasets/summary") return json(sampleSummary);
    if (url === "/api/targets") return json({ targets: [{ name: "orin", ssh: "m@orin" }] });
    if (url === "/api/jobs") return json({ ok: true, jobs: [] });
    if (url === "/api/hub") return json({ user: "alice", orgs: [], reason: null });
    if (url.includes("/clip")) return json({ error: "No clip" }, 404);
    return json({ ok: true });
  });
}
