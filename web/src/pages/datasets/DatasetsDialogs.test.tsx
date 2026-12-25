import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, test, vi } from "vitest";
import { resetDatasetsState } from "../../state/datasets";
import { tellsItself, watchFinishedJobs } from "../../state/jobNews";
import { loadJobs, resetJobs, useJobs } from "../../state/jobs";
import { usePanel } from "../../state/panel";
import { resetRecording } from "../../state/recording";
import { ack, json, resetPanel } from "../../test/panel";
import { DialogSafety } from "../../ui";
import Datasets from "./Datasets";
import { mockBaseApi, renderDatasets, sampleDatasets } from "./fixtures";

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
  const clip = "/api/episodes/0/clip?dataset_id=id-cube&camera=front";

  test("the first episode plays small beside the facts, and opens the viewer", async () => {
    resetPanel({ operator: true });
    URL.createObjectURL = vi.fn(() => "blob:first");
    URL.revokeObjectURL = vi.fn();
    const asked: string[] = [];
    mockBaseApi((url) => {
      asked.push(url);
      return url === clip ? new Response(new Blob(["mp4"])) : null;
    });
    const page = renderDatasets("id-cube");
    const link = await screen.findByRole("link", { name: "Watch episode 1" });
    await waitFor(() => expect(link.querySelector("video")).toHaveAttribute("src", "blob:first"));
    expect(link).toHaveAttribute("href", "#/datasets/id-cube/episodes/1");
    expect(asked.filter((url) => url.includes("/clip"))).toEqual([clip]); // one camera is enough
    page.unmount();
    expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:first");
  });

  test("a mock recording has no video, and says so before anybody asks", async () => {
    resetPanel({ operator: true });
    const asked: string[] = [];
    mockBaseApi((url) => {
      asked.push(url);
      return url === "/api/datasets" ? json({ datasets: [{ ...sampleDatasets[2], source: "mock" }] }) : null;
    });
    renderDatasets("id-cube");
    expect(await screen.findByRole("button", { name: /Look at episodes/ })).toHaveAccessibleDescription(/mock arm/);
    expect(asked.filter((url) => url.includes("/clip"))).toEqual([]);
  });

  test("without a video the reason stands there", async () => {
    resetPanel({ operator: true });
    mockBaseApi((url) => (url === clip ? json({ error: "The video file is missing." }, 400) : null));
    renderDatasets("id-cube");
    expect(await screen.findByText("The video file is missing.")).toBeVisible();
  });

  test("the viewer's link opens the deletion with its episode chosen, and nothing is deleted by it", async () => {
    resetPanel({ operator: true });
    const sent: string[] = [];
    mockBaseApi((url, init) => { if (init?.method === "POST") sent.push(url); return null; });
    location.hash = "#/datasets/id-pencil/delete/3";
    renderDatasets("id-pencil", "3");
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByRole("button", { name: "3" })).toHaveAttribute("aria-pressed", "true");
    expect(within(dialog).getByRole("status")).toHaveTextContent("29"); // what stays
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(location.hash).toBe("#/datasets/id-pencil"); // which closes it
    expect(sent.filter((url) => url === "/api/jobs")).toEqual([]);
  });

  test("a link with something else than a number chooses nothing", async () => {
    resetPanel({ operator: true });
    mockBaseApi();
    renderDatasets("id-pencil", "1-5");
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).queryAllByRole("button", { pressed: true })).toEqual([]);
  });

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
          ok: true, path: "/data/u", parent: "/data",
          shortcuts: [{ name: "Home", path: "/data/u" }],
          folders: [{ name: "ext", path: "/data/u/ext", dataset: true }], truncated: false,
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
    expect(tellsItself.get("imp-1")).toBe("all"); // the dialog tells the end: no message besides
  });

  test("a copy that ends at once is told only by its own window", async () => {
    resetPanel({ operator: true });
    const plan = { name: "ext", name_free: true, episodes: 4, frames: 120, fps: 30, bytes: 1000, files: 2, cameras: [], tasks: ["Grab"], warnings: [], training_problems: [], problems: [], free_bytes: 5e9, approval: "a" };
    let started = false;
    mockBaseApi((url) => {
      if (url === "/api/import/folders") return json({ ok: true, path: "/data", parent: "/", shortcuts: [], folders: [{ name: "ext", path: "/data/ext", dataset: true }], truncated: false });
      if (url === "/api/import/preview") return json({ ok: true, plan });
      if (url === "/api/import") { started = true; return json({ ok: true, id: "imp-1" }, 202); }
      if (url === "/api/jobs") return json({ ok: true, jobs: started ? [{ id: "imp-1", kind: "import_folder", dataset: "ext", state: "done", progress: 1, phase: null, message: null }] : [] });
      return null;
    });
    location.hash = "#/datasets";
    await loadJobs();
    const off = watchFinishedJobs();
    await loadJobs();
    // The list with the finished job comes before React has shown the next step.
    renderDatasets();
    fireEvent.click(await screen.findByRole("button", { name: "Add dataset" }));
    const dialog = screen.getByRole("dialog");
    fireEvent.click(await within(dialog).findByRole("button", { name: /ext/ }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Check dataset" }));
    await within(dialog).findByText("LeRobot v3 dataset");
    fireEvent.click(within(dialog).getByRole("button", { name: "Add dataset" }));
    await waitFor(() => expect(useJobs.getState().jobs.map(({ state }) => state)).toEqual(["done"]));
    await act(async () => { await new Promise((done) => setTimeout(done, 20)); });
    off();
    expect(usePanel.getState().notices.filter(({ source }) => source === "job imp-1")).toEqual([]);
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

  test("changing delete route from episode 2 to 3 resets selection and confirmation, and delete never matches by name", async () => {
    resetPanel({ operator: true });
    mockBaseApi();

    const { rerender } = renderDatasets("id-pencil", "2");
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByLabelText("Episodes to delete")).toHaveValue("2");
    fireEvent.click(within(dialog).getByRole("button", { name: /Review deleting 1 episode/ }));
    expect(within(dialog).getByRole("button", { name: "Delete 1 episode" })).toBeTruthy();

    rerender(
      <DialogSafety value={<button type="button">E-STOP</button>}>
        <Datasets open="id-pencil" remove="3" />
      </DialogSafety>,
    );
    const updated = screen.getByRole("dialog");
    expect(within(updated).getByLabelText("Episodes to delete")).toHaveValue("3");
    expect(within(updated).queryByRole("button", { name: "Delete 1 episode" })).toBeNull();

    // A delete route with a dataset name (not its dataset_id) must not open the wrong dataset.
    rerender(
      <DialogSafety value={<button type="button">E-STOP</button>}>
        <Datasets open="pencil" remove="3" />
      </DialogSafety>,
    );
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  test("DeleteEpisodes handles >500 episodes without rendering hundreds of boxes and ignores unsafe route numbers", async () => {
    resetPanel({ operator: true });
    mockBaseApi((url) => (
      url === "/api/datasets"
        ? json({ datasets: [{ ...sampleDatasets[0], episodes: 600 }] })
        : null
    ));

    renderDatasets("id-pencil", "9007199254740992");
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByLabelText("Episodes to delete")).toHaveValue("");
    expect(within(dialog).queryByRole("group", { name: "Episodes" })).toBeNull();
    expect(within(dialog).getByText(/600 episodes/i)).toBeTruthy();
  });

  test("SendDataset locks form while submitting, re-previews on 409 review, and drops review if target disappears", async () => {
    resetPanel({ operator: true });
    let previewCalls = 0;
    let resolveApprove!: (r: Response) => void;
    const pendingApprove = new Promise<Response>((resolve) => { resolveApprove = resolve; });

    mockBaseApi((url, init) => {
      if (url === "/api/jobs/preview") {
        previewCalls++;
        const body = JSON.parse(String(init?.body));
        const dest = body.kind === "ssh_send" ? `ssh:${body.params.target}` : `alice/pencil-v${previewCalls}`;
        return json({
          ok: true,
          plan: {
            destination: dest, account: body.kind === "hub_push" ? "alice" : null,
            visibility: body.kind === "hub_push" ? "private" : null,
            files: ["meta/info.json"], replace: [], remove: [], bytes: 1024, approval: `appr-${previewCalls}`,
          },
        });
      }
      if (url === "/api/jobs" && init?.method === "POST") return pendingApprove;
      return null;
    });

    renderDatasets("id-pencil");
    await screen.findByRole("heading", { name: "pencil" });
    fireEvent.click(screen.getByRole("button", { name: "Upload / Send" }));
    const dialog = screen.getByRole("dialog");
    await waitFor(() => expect(within(dialog).getByLabelText("Repository")).toHaveValue("alice/pencil"));

    fireEvent.click(within(dialog).getByRole("button", { name: "Review upload" }));
    await within(dialog).findByText("alice/pencil-v1");
    fireEvent.click(within(dialog).getByRole("button", { name: "Approve and upload" }));

    // While submitting, mode switcher is disabled so user cannot mutate destination mid-submit.
    expect(within(dialog).getByRole("radio", { name: "Another computer (SSH)" })).toBeDisabled();

    // 409 review: true triggers a fresh preview and displays the refreshed destination.
    resolveApprove(json({ ok: false, error: "Destination changed", review: true }, 409));
    await within(dialog).findByText("alice/pencil-v2");
    expect(previewCalls).toBe(2);

    // Switching to SSH, previewing target "orin", then targets changing drops the old SSH review.
    fireEvent.click(within(dialog).getByRole("radio", { name: "Another computer (SSH)" }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Review send" }));
    await within(dialog).findByText("ssh:orin");
    const { useJobs } = await import("../../state/jobs");
    useJobs.setState({ targets: [{ name: "backup", ssh: "m@backup" }] });
    await waitFor(() => expect(within(dialog).queryByText("ssh:orin")).toBeNull());
  });

  test("with many episodes the number to play can be cleared and typed again", async () => {
    resetPanel({ operator: true });
    mockBaseApi((url) => (url === "/api/datasets" ? json({ datasets: [{ ...sampleDatasets[0], episodes: 600 }] }) : null));
    renderDatasets("id-pencil");
    const number = await screen.findByRole("spinbutton", { name: "Episode" });
    fireEvent.change(number, { target: { value: "" } });
    expect(number).toHaveValue(null);
    fireEvent.change(number, { target: { value: "42" } });
    expect(number).toHaveValue(42);
    fireEvent.change(number, { target: { value: "9000" } });
    fireEvent.blur(number);
    expect(number).toHaveValue(600);
  });
});
