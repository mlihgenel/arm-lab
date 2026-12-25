import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test, vi } from "vitest";
import { resetConfig } from "../../state/config";
import { resetHub } from "../../state/hub";
import { usePanel } from "../../state/panel";
import { usePrefs } from "../../state/prefs";
import { resetRecording } from "../../state/recording";
import { change, loadSettings, resetSettings, setLimit, useSettings, type SettingsData } from "../../state/settings";
import { json, resetPanel, status } from "../../test/panel";
import { settings } from "../../test/settings";
import { Settings } from "./Settings";

let data: SettingsData, posts: { path: string; body: Record<string, unknown> }[], reads: number, folders: string[], gone: string;
let config: object;
let login: Record<string, unknown>, account: Record<string, unknown>;
beforeEach(() => {
  localStorage.clear();
  resetPanel(); resetConfig(); config = {}; resetSettings(); resetHub(); resetRecording();
  data = settings(); posts = []; reads = 0; folders = []; gone = "";
  account = { state: "signed_in", user: "alice", orgs: ["lab"], token_source: "saved", computer: "orin", checked_at: null, reason: null };
  login = { state: "idle", user_code: null, url: null, expires_in: null, user: null, error: null, sign_in_problem: null, sign_out_problem: null };
  vi.stubGlobal("fetch", vi.fn(async (path: string, options?: RequestInit) => {
    const body = options?.body ? JSON.parse(options.body as string) : {};
    if (path === "/api/import/folders") {
      folders.push(body.path ?? "");
      if (body.path === gone && gone) return json({ error: "This folder is gone." }, 404);
      return json({ path: body.path ?? "/data", parent: "/", shortcuts: [], folders: [{ name: "new", path: "/data/new", dataset: false }], truncated: false });
    }
    if (options?.method === "POST") { posts.push({ path, body }); return json({ applied: "live", deleted: 1, name: "cup" }); }
    if (path === "/api/config") return json({ mode: "run", generation: 1, ...config });
    if (path === "/api/settings") { reads++; return json(data); }
    if (path === "/api/datasets") return json({ datasets: [{ name: "a", dataset_id: "1", root_kind: "write" }, { name: "b", dataset_id: "2", root_kind: "write" }, { name: "c", dataset_id: "3", root_kind: "read" }] });
    return json(path.startsWith("/api/hub/login") ? login : account);
  }));
});
const save = () => screen.getByRole("button", { name: "Save" }) as HTMLButtonElement;
const press = (name: string | RegExp) => userEvent.click(screen.getByRole("button", { name }));

test("it is said when a new value is used, before it is saved: once where all are alike", async () => {
  const { rerender } = render(<Settings open="picture" />);
  await screen.findByLabelText("Pictures per second");
  expect(screen.getAllByText(/In use as soon as you save\./)).toHaveLength(1);
  rerender(<Settings open="recording" />);
  expect(screen.getAllByText(/In use as soon as you save\./)).toHaveLength(1);
  expect(screen.getByText(/Can only be saved while the arm is disconnected\./)).toBeTruthy();
  rerender(<Settings open="storage" />);
  expect(screen.getAllByText(/In use as soon as you save\./)).toHaveLength(1);
});
test("a picture setting is saved while the arm is connected", async () => {
  data = settings({ reconnect: "Disconnect the arm first." });
  render(<Settings open="picture" />);
  const field = await screen.findByLabelText("Pictures per second");
  expect(save().disabled).toBe(true);
  await userEvent.clear(field); await userEvent.type(field, "99");
  expect(save().disabled).toBe(true); // no value
  await userEvent.clear(field); await userEvent.type(field, "20");
  expect(within(screen.getByRole("navigation")).getByText("not saved")).toBeTruthy();
  await userEvent.click(save());
  expect(posts[0]!.body).toEqual({ changes: { "preview.fps": 20 }, revision: "r1" });
  expect(await screen.findByText("Saved. It is in use now.")).toBeTruthy();
});
test("what needs a new connection says why it cannot be saved, and is not sent", async () => {
  data = settings({ reconnect: "Disconnect the arm first." });
  render(<Settings open="recording" />);
  await userEvent.click(await screen.findByRole("checkbox"));
  expect(screen.getByText("Disconnect the arm first.")).toBeTruthy();
  expect(save().disabled).toBe(true);
  await press("Discard");
  expect((screen.getByRole("checkbox") as HTMLInputElement).checked).toBe(false);
  expect(screen.queryByText("Disconnect the arm first.")).toBeNull();
});
test("discard also forgets what was no value", async () => {
  render(<Settings open="picture" />);
  const field = await screen.findByLabelText("Quality");
  await userEvent.clear(field); await userEvent.type(field, "5");
  await press("Discard");
  expect((screen.getByLabelText("Quality") as HTMLInputElement).value).toBe("70");
});
test("only rates that the control loop can keep are offered", async () => {
  render(<Settings open="recording" />);
  const rate = await screen.findByLabelText("Recorded frames per second");
  expect(within(rate).getAllByRole("option").map((one) => one.textContent)).toEqual(["5", "6", "10", "12", "15", "20", "30", "60"]);
  await userEvent.selectOptions(rate, "15");
  expect(screen.getByText("Datasets recorded at 30 per second can only be continued at 30.")).toBeTruthy();
});
test("a new folder for recordings: what happens to the old one is said before it is saved", async () => {
  render(<Settings open="storage" />);
  await userEvent.click(await screen.findByRole("button", { name: "Folder for new recordings: Choose…" }));
  const dialog = within(await screen.findByRole("dialog"));
  await userEvent.click(await dialog.findByRole("button", { name: "new" }));
  await vi.waitFor(() => expect(folders).toEqual(["/data/sets", "/data/new"]));
  await userEvent.click(dialog.getByRole("button", { name: "Use this folder" }));
  expect(screen.getByText("New recordings go to the new folder. The 2 datasets in the old folder stay there and in the list.")).toBeTruthy();
  expect(posts).toEqual([]);
  await userEvent.click(save());
  expect(posts[0]!.body).toMatchObject({ changes: { "datasets.write_root": "/data/new" } });
});
test("a folder that is gone, as with a disk that was taken out: another one can be chosen", async () => {
  gone = "/data/sets";
  render(<Settings open="storage" />);
  await userEvent.click(await screen.findByRole("button", { name: "Folder for new recordings: Choose…" }));
  expect(await screen.findByText("This folder is gone.")).toBeTruthy();
  expect(await screen.findByRole("button", { name: "new" })).toBeTruthy();
});
test("more folders are read or not any more", async () => {
  render(<Settings open="storage" />);
  await userEvent.click(await screen.findByRole("button", { name: "Do not read /data/old any more" }));
  await userEvent.click(save());
  expect(posts[0]!.body).toMatchObject({ changes: { "datasets.read_roots": [] } });
});
test("emptying the trash names what is lost, and deletes only that", async () => {
  const row = { entry: "cup-20261224-101500", name: "cup", deleted_at: "2026-12-24T10:15:00", bytes: 2e6 };
  data = settings({ storage: { root: "/data/sets", free_bytes: 5e9, trash: [row] } });
  render(<Settings open="storage" />);
  await userEvent.click(await screen.findByRole("button", { name: "Delete all for good…" }));
  const dialog = within(screen.getByRole("dialog", { name: "Delete 1 dataset for good?" }));
  expect(dialog.getByText(/cannot be brought back/)).toBeTruthy();
  expect(dialog.getByText(/^cup \(/)).toBeTruthy();
  expect(posts).toEqual([]);
  data = settings({ storage: { root: "/other", free_bytes: 5e9, trash: [row, { ...row, entry: "later" }] } });
  act(() => usePanel.setState({ status: status({ generation: 2 }) })); // read again meanwhile
  await vi.waitFor(() => expect(reads).toBe(2));
  await userEvent.click(dialog.getByRole("button", { name: "Delete for good" }));
  expect(posts).toEqual([{ path: "/api/trash/empty", body: { entries: ["cup-20261224-101500"], root: "/data/sets" } }]);
});
test("raising the spending limit asks again; lowering it does not", async () => {
  render(<Settings open="training" />);
  const field = await screen.findByLabelText("Most that one training may cost");
  await userEvent.clear(field); await userEvent.type(field, "20");
  await userEvent.click(save());
  expect(posts).toEqual([]);
  expect(screen.getByText("One training may then cost up to $20 instead of $10.00.")).toBeTruthy();
  await press("Raise to $20");
  expect(posts[0]!.body).toEqual({ max_job_usd: "20", revision: "t1", confirm_increase: true });
  await vi.waitFor(() => expect(save()).toBeTruthy());
  await userEvent.clear(field); await userEvent.type(field, "5");
  await userEvent.click(save());
  expect(posts[1]!.body).toEqual({ max_job_usd: "5", revision: "t1", confirm_increase: false });
});
test("without control nothing can be changed", async () => {
  resetPanel({ operator: false });
  const { rerender } = render(<Settings open="picture" />);
  expect((await screen.findByLabelText("Quality")).closest("fieldset")!.disabled).toBe(true);
  expect(screen.getByText(/Take control first/)).toBeTruthy();
  rerender(<Settings open="training" />);
  expect((screen.getByLabelText("Most that one training may cost") as HTMLInputElement).disabled).toBe(true);
});
test("a device that cannot be changed says why, once", async () => {
  data = settings({ locked: "The built-in demo cannot be edited." });
  render(<Settings open="picture" />);
  expect(await screen.findAllByText("The built-in demo cannot be edited.")).toHaveLength(1);
});
test("a device file that was changed by hand is said to be so", async () => {
  data = settings({ device: { changed_on_disk: true, revision: "r9" } });
  render(<Settings open="picture" />);
  expect(await screen.findByText(/changed outside this panel/)).toBeTruthy();
  await press("Use the file now");
  expect(posts).toEqual([{ path: "/api/settings/device", body: { changes: {}, revision: "r9" } }]);
});
test("a device file that was changed by hand waits for the arm to be let go", async () => {
  data = settings({ device: { changed_on_disk: true }, locked: "Disconnect the arm first." });
  render(<Settings open="picture" />);
  expect((await screen.findByRole("button", { name: "Use the file now" }) as HTMLButtonElement).disabled).toBe(true);
  expect(screen.getByText("Disconnect the arm first.")).toBeTruthy();
});
test("the settings are read again when the arm is connected or let go", async () => {
  render(<Settings open="picture" />);
  await screen.findByLabelText("Quality");
  const before = reads;
  act(() => usePanel.setState({ status: status({ state: "DISCONNECTED" as never }) }));
  await vi.waitFor(() => expect(reads).toBe(before + 1));
});
test("signing in with another account, and out, ask first", async () => {
  render(<Settings open="hub" />);
  expect(await screen.findByText("alice")).toBeTruthy();
  await press("Sign out");
  expect(posts).toEqual([]);
  await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Cancel" }));
  await press("Use another account");
  expect(posts).toEqual([]);
  login = { ...login, state: "waiting", user_code: "AB-12", url: "https://huggingface.co/device", expires_in: 61 };
  await press("Continue");
  expect(await screen.findByText("AB-12")).toBeTruthy();
  expect(screen.getByText("1:01 left")).toBeTruthy();
  const link = screen.getByRole("link", { name: "Open Hugging Face" });
  expect([link.getAttribute("href"), link.getAttribute("rel")]).toEqual(["https://huggingface.co/device", "noopener noreferrer"]);
  expect(posts.map(({ path }) => path)).toEqual(["/api/hub/login"]);
});
test("what belongs to this browser is kept at once", async () => {
  render(<Settings />);
  await userEvent.click(within(screen.getByRole("radiogroup", { name: "The panel opens on" })).getByRole("radio", { name: "Operate" }));
  expect(usePrefs.getState().start).toBe("operate");
  expect(JSON.parse(localStorage.getItem("armlab.panel")!).start).toBe("operate");
  expect(posts).toEqual([]);
});
test("limits and computers are shown", async () => {
  data = settings({ targets: [{ name: "gpu", ssh: "me@gpu" }] });
  const { rerender } = render(<Settings open="safety" />);
  expect(await screen.findByText("warns at 65 °C, stops at 70 °C")).toBeTruthy();
  expect(screen.getByText("The arm holds its place")).toBeTruthy();
  rerender(<Settings open="targets" />);
  expect(screen.getByText("me@gpu")).toBeTruthy();
});
test("what another tab changed meanwhile is told, and nothing is saved from old values", async () => {
  render(<Settings open="picture" />);
  await screen.findByLabelText("Pictures per second");
  act(() => change("preview.fps", 20));
  data = settings({ values: { "preview.fps": 10 } });
  await act(async () => { await loadSettings(); });
  expect(screen.getByText(/changed elsewhere meanwhile: Pictures per second/)).toBeTruthy();
  act(() => useSettings.setState({ failed: true }));
  expect(save().disabled).toBe(true);
});
test("without a connection the account cannot be changed, and with control again its sign-in is read", async () => {
  account = { ...account, state: "no_login", user: null, orgs: [], token_source: null };
  render(<Settings open="accounts" />);
  const button = await screen.findByRole("button", { name: "Sign in" }) as HTMLButtonElement;
  await waitFor(() => expect(button.disabled).toBe(false));
  act(() => usePanel.setState({ link: "lost" }));
  expect((screen.getByRole("button", { name: "Sign in" }) as HTMLButtonElement).disabled).toBe(true);
  login = { ...login, state: "waiting", expires_in: 60 }; // the code is only for who has control
  act(() => usePanel.setState({ link: "open", status: status({ operator: false }) }));
  await screen.findByText("The tab in control is signing in.");
  login = { ...login, user_code: "NEW-1", url: "https://huggingface.co/device" };
  act(() => usePanel.setState({ status: status({ operator: true }) }));
  expect(await screen.findByText("NEW-1")).toBeTruthy();
});
test("neither the trash nor the limit is changed from what could not be read again", async () => {
  data = settings({ storage: { root: "r", free_bytes: 5e9, trash: [{ entry: "a-1", name: "a", deleted_at: "2026-01-01T00:00:00", bytes: 5 }] } });
  const { rerender } = render(<Settings open="storage" />);
  await screen.findByRole("button", { name: "Put back: a" });
  act(() => useSettings.setState({ failed: true }));
  for (const button of screen.getAllByRole("button", { name: /Put back: a|Delete all/ })) expect((button as HTMLButtonElement).disabled).toBe(true);
  rerender(<Settings open="training" />);
  act(() => setLimit("5"));
  expect(save().disabled).toBe(true);
});
test("the arms: where each one is, and one of them can be calibrated alone", async () => {
  config = { robot: { id: "f7", port: "/dev/f" }, teleop: { id: "l7", port: "/dev/l" }, uncalibrated: ["leader"] };
  render(<Settings open="device" />);
  expect(await screen.findByText("/dev/f · f7")).toBeTruthy();
  expect(screen.getByText("/dev/l · Not calibrated yet")).toBeTruthy();
  expect(screen.getByRole("link", { name: "Calibrate the follower" }).getAttribute("href")).toBe("#/setup/follower");
  expect(screen.getByRole("link", { name: "Calibrate the leader" }).getAttribute("href")).toBe("#/setup/leader");
  expect(screen.getByRole("link", { name: "Change ports or cameras" }).getAttribute("href")).toBe("#/setup");
});
test("the arms: none set up yet", async () => {
  config = { needs_setup: true };
  render(<Settings open="device" />);
  expect((await screen.findByRole("link", { name: "Set up your arms" })).getAttribute("href")).toBe("#/setup");
  expect(screen.queryByRole("link", { name: "Calibrate the follower" })).toBeNull();
  expect(screen.queryByText("Device file")).toBeNull(); // it is a built-in one
});
