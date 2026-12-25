import { afterEach, describe, expect, test, vi } from "vitest";
import { json } from "../test/panel";
import { cancelJob, listImportFolders, loadJobs, loadTargets, previewImport, previewTransfer, resetJobs, startImport, submitJob, useJobs } from "./jobs";

afterEach(() => {
  resetJobs();
  vi.restoreAllMocks();
});

describe("jobs state", () => {
  test("loads jobs and targets and ignores stale job responses", async () => {
    let firstResolve!: (r: Response) => void;
    const first = new Promise<Response>((resolve) => { firstResolve = resolve; });
    const fetchMock = vi.spyOn(globalThis, "fetch")
      .mockReturnValueOnce(first)
      .mockResolvedValueOnce(json({ ok: true, jobs: [{ id: "j2", kind: "merge_datasets", dataset: "newer", state: "done" }] }))
      .mockResolvedValueOnce(json({ targets: [{ name: "orin", ssh: "m@orin" }] }));

    const p1 = loadJobs();
    const p2 = loadJobs();
    await p2;
    expect(useJobs.getState().jobs.map((j) => j.id)).toEqual(["j2"]);

    firstResolve(json({ ok: true, jobs: [{ id: "j1", kind: "merge_datasets", dataset: "older", state: "running" }] }));
    await p1;
    expect(useJobs.getState().jobs.map((j) => j.id)).toEqual(["j2"]);

    await loadTargets();
    expect(useJobs.getState().targets).toEqual([{ name: "orin", ssh: "m@orin" }]);
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });

  test("previews and submits transfer jobs and propagates review flag on 409", async () => {
    vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(json({ ok: true, plan: { destination: "u/d", files: ["meta/info.json"], replace: [], remove: [], bytes: 120, approval: "tok-1" } }))
      .mockResolvedValueOnce(json({ ok: false, error: "Destination changed", review: true }, 409))
      .mockResolvedValueOnce(json({ ok: true, id: "job-42" }, 202));

    const plan = await previewTransfer("hub_push", "pencil", "d1", { repo_id: "u/pencil", private: true });
    expect(plan.approval).toBe("tok-1");

    await expect(submitJob("hub_push", "pencil", "d1", { repo_id: "u/pencil", private: true, approval: "tok-1" }))
      .rejects.toMatchObject({ status: 409, review: true });

    const id = await submitJob("hub_push", "pencil", "d1", { repo_id: "u/pencil", private: true, approval: "tok-2" });
    expect(id).toBe("job-42");
  });

  test("lists import folders, previews, starts and cancels jobs", async () => {
    vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(json({ ok: true, path: "/home/u", parent: "/home", shortcuts: [], folders: [{ name: "ds1", path: "/home/u/ds1", dataset: true }], truncated: false }))
      .mockResolvedValueOnce(json({ ok: true, plan: { name: "ds1", name_free: true, episodes: 5, frames: 150, fps: 30, bytes: 1000, files: 3, skipped: 0, cameras: [], tasks: [], warnings: [], training_problems: [], problems: [], free_bytes: 50000, approval: "imp-1" } }))
      .mockResolvedValueOnce(json({ ok: true, id: "imp-job" }, 202))
      .mockResolvedValueOnce(json({ ok: true, jobs: [{ id: "imp-job", kind: "import_folder", dataset: "ds1", state: "running" }] }))
      .mockResolvedValueOnce(json({ ok: true }, 202))
      .mockResolvedValueOnce(json({ ok: true, jobs: [{ id: "imp-job", kind: "import_folder", dataset: "ds1", state: "cancelled" }] }));

    const listing = await listImportFolders();
    expect(listing.folders[0]?.dataset).toBe(true);
    const plan = await previewImport({ source: "folder", path: "/home/u/ds1" });
    expect(plan.approval).toBe("imp-1");
    const jobId = await startImport({ source: "folder", path: "/home/u/ds1", name: "ds1", approval: "imp-1" });
    expect(jobId).toBe("imp-job");
    await cancelJob("imp-job");
    expect(useJobs.getState().jobs[0]?.state).toBe("cancelled");
  });
});
