import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, test, vi } from "vitest";
import { resetDatasetsState } from "../../state/datasets";
import { resetJobs } from "../../state/jobs";
import { resetRecording } from "../../state/recording";
import { ack, json, resetPanel } from "../../test/panel";
import { DialogSafety } from "../../ui";
import Datasets from "./Datasets";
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

describe("Datasets detail, dialogs and safety", () => {
  test("every action of the old page is reachable and confirmations are required", async () => {
    resetPanel({ operator: true, sim: true, state: "IDLE" });
    let trashSubmitted = 0;
    let deleteEpisodesSubmitted = 0;
    let hubTransferSubmitted = 0;
    let sshTransferSubmitted = 0;
    let replayLoaded = 0;
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });

    mockBaseApi((url, init) => {
      if (url.includes("/hub-check")) return json({ state: "hub_verified", checked_at: "2026-12-25T10:00:00" });
      if (url.includes("/delete?")) { trashSubmitted++; return json({ ok: true, moved_to: ".trash/pencil" }); }
      if (url === "/api/jobs/preview") {
        const body = JSON.parse(String(init?.body));
        const isSsh = body.kind === "ssh_send";
        return json({
          ok: true,
          plan: {
            destination: isSsh ? "m@orin:~/datasets/pencil" : "alice/pencil",
            account: isSsh ? null : "alice",
            visibility: isSsh ? null : "private",
            files: ["meta/info.json"],
            replace: [],
            remove: [],
            bytes: 2048,
            approval: isSsh ? "ssh-appr" : "hub-appr",
          },
        });
      }
      if (url === "/api/jobs" && init?.method === "POST") {
        const body = JSON.parse(String(init.body));
        if (body.kind === "delete_episodes") deleteEpisodesSubmitted++;
        if (body.kind === "hub_push") hubTransferSubmitted++;
        if (body.kind === "ssh_send") sshTransferSubmitted++;
        return json({ ok: true, id: "job-1" }, 202);
      }
      if (url === "/api/replay/load") { replayLoaded++; return json({ ok: true }); }
      if (url === "/api/import/folders") {
        return json({
          ok: true, path: "/home/u", parent: "/home",
          shortcuts: [{ name: "Home", path: "/home/u" }],
          folders: [{ name: "ext", path: "/home/u/ext", dataset: true }], truncated: false,
        });
      }
      if (url === "/api/import/preview") {
        return json({
          ok: true,
          plan: {
            name: "ext", name_free: true, episodes: 4, frames: 120, fps: 30, bytes: 1000, files: 2,
            cameras: [{ name: "front", width: 640, height: 480 }], tasks: ["Grab"], warnings: [],
            training_problems: [], problems: [], free_bytes: 5_000_000_000, approval: "imp-appr",
          },
        });
      }
      if (url === "/api/import") return json({ ok: true, id: "imp-1" }, 202);
      if (url === "/api/estop") return ack("estop");
      return null;
    });

    renderDatasets("id-pencil");
    await screen.findByRole("heading", { name: "pencil" });

    // Preview slot exists with no fake image.
    const slot = document.querySelector("[data-slot='episode-preview']");
    expect(slot).not.toBeNull();
    expect(slot?.querySelector("img")).toBeNull();

    // Copy revision & Hub check.
    fireEvent.click(screen.getByRole("button", { name: "Copy" }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith("abcdef1234567890abcdef1234567890abcdef12"));
    fireEvent.click(screen.getByRole("button", { name: "Check on Hub" }));
    await waitFor(() => expect(screen.getByText(/2026-12-25/)).toBeTruthy());

    // Look at episodes goes to #/datasets/<id>/episodes/1.
    fireEvent.click(screen.getByRole("button", { name: "Look at episodes" }));
    expect(location.hash).toBe("#/datasets/id-pencil/episodes/1");

    // Replay on simulated arm.
    fireEvent.click(screen.getByRole("button", { name: "Play on the simulated arm" }));
    await waitFor(() => expect(replayLoaded).toBe(1));

    // Delete episodes requires explicit confirmation.
    fireEvent.click(screen.getByRole("button", { name: "Delete episodes…" }));
    const epDialog = screen.getByRole("dialog");
    expect(within(epDialog).getByRole("button", { name: "E-STOP" })).toBeTruthy();
    fireEvent.change(within(epDialog).getByLabelText("Episodes to delete"), { target: { value: "2-3" } });
    fireEvent.click(within(epDialog).getByRole("button", { name: /Review deleting 2 episodes/ }));
    expect(deleteEpisodesSubmitted).toBe(0);
    fireEvent.click(within(epDialog).getByRole("button", { name: "Delete 2 episodes" }));
    await waitFor(() => expect(deleteEpisodesSubmitted).toBe(1));

    // Hub upload: public warning + preview + approval confirmation.
    fireEvent.click(screen.getByRole("button", { name: "Upload / Send" }));
    const sendDialog = screen.getByRole("dialog");
    expect(within(sendDialog).getByRole("button", { name: "E-STOP" })).toBeTruthy();
    await waitFor(() => expect(within(sendDialog).getByLabelText("Repository")).toHaveValue("alice/pencil"));
    fireEvent.click(within(sendDialog).getByLabelText("Private repository"));
    expect(within(sendDialog).getByText(/anyone on the internet/i)).toBeTruthy();
    fireEvent.click(within(sendDialog).getByRole("button", { name: "Review upload" }));
    await within(sendDialog).findByText("Nothing on the destination will be removed.");
    expect(hubTransferSubmitted).toBe(0);
    fireEvent.click(within(sendDialog).getByRole("button", { name: "Approve and upload" }));
    await waitFor(() => expect(hubTransferSubmitted).toBe(1));

    // SSH send: preview + approval confirmation.
    fireEvent.click(screen.getByRole("button", { name: "Upload / Send" }));
    const sshDialog = screen.getByRole("dialog");
    fireEvent.click(within(sshDialog).getByRole("radio", { name: "Another computer (SSH)" }));
    fireEvent.click(within(sshDialog).getByRole("button", { name: "Review send" }));
    await within(sshDialog).findByText("m@orin:~/datasets/pencil");
    expect(sshTransferSubmitted).toBe(0);
    fireEvent.click(within(sshDialog).getByRole("button", { name: "Approve and send" }));
    await waitFor(() => expect(sshTransferSubmitted).toBe(1));

    // Move to trash requires confirmation dialog (with E-STOP).
    fireEvent.click(screen.getByRole("button", { name: "Move to trash" }));
    expect(trashSubmitted).toBe(0);
    const trashDialog = screen.getByRole("dialog");
    expect(within(trashDialog).getByRole("button", { name: "E-STOP" })).toBeTruthy();
    fireEvent.click(within(trashDialog).getByRole("button", { name: "Move to trash" }));
    await waitFor(() => expect(trashSubmitted).toBe(1));

    // Add dataset dialog: folder browser -> preview -> copy progress.
    fireEvent.click(screen.getByRole("button", { name: "Add dataset" }));
    const addDialog = screen.getByRole("dialog");
    expect(within(addDialog).getByRole("button", { name: "E-STOP" })).toBeTruthy();
    await within(addDialog).findByRole("button", { name: /ext/ });
    fireEvent.click(within(addDialog).getByRole("button", { name: /ext/ }));
    fireEvent.click(within(addDialog).getByRole("button", { name: "Check dataset" }));
    await within(addDialog).findByText("LeRobot v3 dataset");
    fireEvent.click(within(addDialog).getByRole("button", { name: "Add dataset" }));
    await within(addDialog).findByText(/Copying dataset in the background/);
  });

  test("viewer without operator control sees disabled write buttons with why", async () => {
    resetPanel({ operator: false });
    mockBaseApi();
    renderDatasets("id-pencil");
    await screen.findByRole("heading", { name: "pencil" });

    expect(screen.getByRole("button", { name: "Add dataset" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Move to trash" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Delete episodes…" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Upload / Send" })).toBeDisabled();
    expect(screen.getAllByText("Take control in this tab first.").length).toBeGreaterThan(0);
  });

  test("late transfer preview response is dropped when dataset selection changes", async () => {
    resetPanel({ operator: true });
    let resolvePreview!: (r: Response) => void;
    const slowPreview = new Promise<Response>((resolve) => { resolvePreview = resolve; });
    mockBaseApi((url) => {
      if (url === "/api/jobs/preview") return slowPreview;
      return null;
    });

    const { rerender } = renderDatasets("id-pencil");
    await screen.findByRole("heading", { name: "pencil" });
    fireEvent.click(screen.getByRole("button", { name: "Upload / Send" }));
    const dialog = screen.getByRole("dialog");
    await waitFor(() => expect(within(dialog).getByLabelText("Repository")).toHaveValue("alice/pencil"));
    fireEvent.click(within(dialog).getByRole("button", { name: "Review upload" }));

    rerender(
      <DialogSafety value={<button type="button">E-STOP</button>}>
        <Datasets open="id-sim" />
      </DialogSafety>,
    );
    await screen.findByRole("heading", { name: "pencil-sim" });

    resolvePreview(json({
      ok: true,
      plan: {
        destination: "alice/pencil-stale", account: "alice", visibility: "private",
        files: ["meta/info.json"], replace: [], remove: [], bytes: 100, approval: "stale-appr",
      },
    }));
    await new Promise((r) => setTimeout(r, 20));
    expect(screen.queryByText("alice/pencil-stale")).toBeNull();
  });
});
