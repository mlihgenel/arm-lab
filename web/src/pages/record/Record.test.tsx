import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import dockCss from "../operate/Operate.module.css";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test, vi } from "vitest";
import { App } from "../../App";
import { live } from "../../api/live";
import { resetConfig } from "../../state/config";
import { usePanel } from "../../state/panel";
import { addTo, resetRecording, setForm, startRecording, useForm, useRecording } from "../../state/recording";
import { ack, front, json, resetPanel, robot, screenWidth, status } from "../../test/panel";

vi.mock("../../stage/loadRenderer", () => ({ loadRenderer: async () => null }));
let sent: { type: string; args: Record<string, unknown> }[];
let refuse: Record<string, string>;
let datasets: Record<string, unknown>[];
let config: Record<string, unknown>;
const old = { name: "old-set", dataset_id: "id1", root_kind: "write", recording_status: "complete", source: "real", task: "Old task", episodes: 7 };
type Over = Parameters<typeof status>[0];

beforeEach(() => {
  vi.useRealTimers();
  localStorage.clear();
  screenWidth(1366);
  location.hash = "#/record";
  sent = []; refuse = {}; datasets = [old];
  config = { generation: 1, mode: "run", recording_unavailable: null, cameras: { front: { width: 640, height: 480 } }, loop: { record_hz: 30 } };
  resetConfig();
  resetRecording();
  vi.spyOn(live, "camera").mockReturnValue(() => {});
  vi.spyOn(live, "joints").mockReturnValue(() => {});
  vi.stubGlobal("fetch", vi.fn(async (path: string, init?: RequestInit) => {
    if (path === "/api/robot") return json(robot);
    if (path === "/api/config") return json(config);
    if (path === "/api/datasets") return json({ datasets });
    if (path === "/api/scenes") return json({ scenes: [{ name: "desk", title: "Tidy desk", task: "Clear the desk", builtin: false, revision: "r", problem: null }] });
    if (path === "/api/stop") { sent.push({ type: "STOP", args: {} }); return ack("stop"); }
    if (path !== "/api/cmd") return json({ ok: true });
    const { type, args } = JSON.parse(String(init!.body));
    sent.push({ type, args });
    return refuse[type] ? json({ type: "error", code: "range", message: refuse[type] }) : ack(type);
  }));
});
const base: Over = { cameras: front, host: { disk_free_gb: 50 } };
async function show(over: Over = {}) {
  resetPanel({ ...base, ...over });
  render(<App />);
  await act(async () => {});
}
const become = (over: Over) => act(async () => usePanel.setState({ status: status({ ...base, ...over }) }));
const job = (phase: string, more: object = {}) => ({ dataset: "new-set", task: "Move it", phase, phase_token: `t-${phase}`, episode: 1,
  episodes_total: 3, episodes_saved: 1, frame: 90, min_frames_to_save: 30, elapsed_s: 3, duration_s: 20, timer_running: false, ...more });
const ready: Over = { state: "RESETTING", job: job("ready") };
const recording: Over = { state: "RECORDING", job: job("recording") };
const dock = () => within(screen.getByRole("group", { name: "Controls" }));
const button = (name: string | RegExp) => dock().getByRole("button", { name }) as HTMLButtonElement;
const type = async (label: string, value: string) => { const box = screen.getByLabelText(label); await userEvent.clear(box); if (value) await userEvent.type(box, value); };
const settle = () => act(() => new Promise((done) => setTimeout(done, 850)));

test("what a recording set out to do is kept, so that Home can offer the rest", async () => {
  await show();
  await type("Name", "my-set"); await type("Task", "Put it down"); await type("Episodes", "12");
  await userEvent.click(button("Start recording"));
  expect(useRecording.getState().goal).toEqual({ dataset: "my-set", episodes: 12 });
  resetRecording(); // the panel is opened again
  expect(useRecording.getState().goal).toEqual({ dataset: "my-set", episodes: 12 });
  refuse.record_start = "no";
  addTo(old); setForm({ episodes: 5 });
  await startRecording(false);
  expect(useRecording.getState().goal?.dataset).toBe("my-set"); // refused: nothing was set out
  refuse = {};
  useRecording.setState({ datasets: [old] });
  await startRecording(false);
  expect(useRecording.getState().goal).toEqual({ dataset: "old-set", episodes: 12 }); // the 7 that were there, and 5 more
});
test("a new dataset is recorded with what the form says, and the form is remembered", async () => {
  await show();
  await type("Name", "my-set");
  await type("Task", "Put the pencil in the cup");
  await type("Episodes", "12");
  await userEvent.click(button("Start recording"));
  expect(sent).toEqual([{ type: "record_start", args: { dataset: "my-set", task: "Put the pencil in the cup", episodes: 12, episode_s: 20, countdown_s: 3, append: false, review: true } }]);
  expect(JSON.parse(localStorage.getItem("armlab.recordForm")!)).toMatchObject({ dataset: "my-set", episodes: 12, append: false });
});
test("a bad form names each field and cannot be sent", async () => {
  await show();
  await type("Name", "Bad Name");
  await type("Task", "");
  await type("Episodes", "0");
  expect(screen.getByText(/Use lowercase letters/)).toBeTruthy();
  expect(screen.getByText("Enter a number from 1 to 500.")).toBeTruthy();
  expect(button("Start recording").disabled).toBe(true);
  expect(dock().getByText("Check the marked fields.")).toBeTruthy();
});
test("an empty task is asked for in words", async () => {
  await show();
  expect(dock().getByText("Write the task first.")).toBeTruthy();
});
test("a name that is taken offers to add to that dataset", async () => {
  await show();
  await type("Name", "old-set");
  await userEvent.click(screen.getByRole("button", { name: "Add to it" }));
  expect((screen.getByLabelText("Task") as HTMLInputElement).value).toBe("Old task");
  await userEvent.click(button("Start recording"));
  expect(sent[0]!.args).toMatchObject({ dataset: "old-set", append: true, dataset_id: "id1", task: "Old task" });
});
test("only datasets that take episodes of this arm can be added to", async () => {
  datasets = [old, { ...old, name: "sim-set", dataset_id: "s", source: "sim" }, { ...old, name: "merged-set", dataset_id: "m", merged: {} },
    { ...old, name: "broken-set", dataset_id: "b", recording_status: "incomplete" }, { ...old, name: "read-set", dataset_id: "r", root_kind: "read" }];
  await show();
  await userEvent.click(screen.getByRole("radio", { name: "Add to one" }));
  expect(within(screen.getByLabelText("Dataset")).getAllByRole("option").map((option) => option.textContent)).toEqual(["old-set · 7 episodes"]);
});
test("a refusal of the agent is shown at the form until it changes", async () => {
  refuse.record_start = "cannot continue: other cameras";
  await show();
  await type("Task", "x");
  await userEvent.click(button("Start recording"));
  expect(screen.getByText("cannot continue: other cameras")).toBeTruthy();
  await type("Task", "y");
  expect(screen.queryByText("cannot continue: other cameras")).toBeNull();
});
test("what is missing is named before recording", async () => {
  await show({ host: { disk_free_gb: 1 }, cameras: { front: { ...front.front, ready: false, problem: "no frames" } } });
  expect(screen.getByText(/1 GB free, .* GB needed/)).toBeTruthy();
  expect(screen.getByText("no frames", { selector: "li span" })).toBeTruthy();
});
test("recording that is not possible here says why", async () => {
  config.recording_unavailable = "Recording needs LeRobot: not installed";
  await show();
  await type("Task", "x");
  expect(dock().getByText("Recording needs LeRobot: not installed")).toBeTruthy();
  expect(button("Start recording").disabled).toBe(true);
});
test("dock: not connected offers Connect", async () => {
  await show({ state: "DISCONNECTED" });
  await userEvent.click(button("Connect"));
  expect(sent[0]!.type).toBe("connect");
});
test("Stop is outlined only beside a main button that can be pressed", async () => {
  await show({ state: "TELEOP", job: { phase: "follow" } });
  expect(button("Start recording").classList).not.toContain(dockCss.main); // no task yet
  await type("Task", "x");
  expect(button("Start recording").classList).toContain(dockCss.main);
});
test("dock: teleop goes on into the recording", async () => {
  setForm({ task: "x" });
  await show({ state: "TELEOP", job: { phase: "follow" } });
  await userEvent.click(button("Start recording"));
  expect(sent.map(({ type }) => type)).toEqual(["record_start"]);
});

test("a rehearsal sends no record command, counts the length and offers a longer one", async () => {
  setForm({ task: "x", episode_s: 1 });
  await show();
  await userEvent.click(button("Rehearse"));
  expect(sent.map(({ type }) => type)).toEqual(["teleop_start"]);
  await become({ state: "TELEOP", job: { phase: "approach" } });
  expect(dock().queryByText(/Rehearsal/)).toBeNull();
  await become({ state: "TELEOP", job: { phase: "follow" } });
  expect(dock().getByText(/Rehearsal/)).toBeTruthy();
  await waitFor(() => expect(dock().getByText("Was 1 s enough?")).toBeTruthy(), { timeout: 2500 });
  await userEvent.click(button("Make it 5 s"));
  expect(useForm.getState().episode_s).toBe(5);
  expect(sent.some(({ type }) => type.startsWith("record"))).toBe(false);
});
test("in a scene of the user its own task is suggested", async () => {
  await show({ sim: true, sim_scene: "desk", state: "DISCONNECTED" });
  await userEvent.click(screen.getByRole("button", { name: /Clear the desk/ }));
  expect((screen.getByLabelText("Task") as HTMLInputElement).value).toBe("Clear the desk");
});

test("a rehearsal in the simulation starts with a new scene", async () => {
  await show({ sim: true });
  await userEvent.click(button("Rehearse"));
  expect(sent.map(({ type }) => type)).toEqual(["sim_reset", "teleop_start"]);
});

test.each([
  ["ready", "Start episode 2", ready], ["countdown", "Start now", { state: "RESETTING", job: job("countdown") }],
  ["recording", "End episode", recording], ["saving", "Queue next", { state: "SAVING", job: job("saving") }],
] as [string, string, Over][])("dock: %s offers %s, with the phase it was pressed in", async (phase, label, over) => {
  await show(over);
  await userEvent.click(button(label));
  expect(sent).toEqual([{ type: "record_next", args: { expected_phase_token: `t-${phase}` } }]);
});
test("dock: approach and closing have nothing to start", async () => {
  await show({ state: "RECORDING", job: job("approach") });
  expect(button("Next").disabled).toBe(true);
  await become({ state: "SAVING", job: job("finalizing") });
  expect(button("Next").disabled).toBe(true);
});
test("dock: a queued next cannot be queued again", async () => {
  await show({ state: "SAVING", job: job("saving", { next_queued: true }) });
  expect(button("Next is queued").disabled).toBe(true);
});
test("redo asks and discards only then", async () => {
  await show(recording);
  await userEvent.click(button("Redo"));
  expect(sent).toEqual([]);
  await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Discard and redo" }));
  expect(sent).toEqual([{ type: "record_rerecord", args: { expected_phase_token: "t-recording" } }]);
});
test("a question about an episode closes when that episode ends", async () => {
  await show(recording);
  await userEvent.click(button("Redo"));
  await become({ state: "SAVING", job: job("saving") });
  expect(screen.queryByRole("dialog")).toBeNull();
});
test("finish says what happens to the running episode", async () => {
  await show(recording);
  await userEvent.click(button("Finish recording"));
  const dialog = within(screen.getByRole("dialog"));
  expect(dialog.getByText(/The running episode is saved/)).toBeTruthy();
  await userEvent.click(dialog.getByRole("button", { name: "Finish recording" }));
  expect(sent).toEqual([{ type: "record_stop", args: { expected_phase_token: "t-recording" } }]);
});
test("finish warns when the episode is too short or will not be kept", async () => {
  await show({ state: "RECORDING", job: job("recording", { frame: 10 }) });
  await userEvent.click(button("Finish recording"));
  expect(within(screen.getByRole("dialog")).getByText(/too short/)).toBeTruthy();
  await become({ state: "RECORDING", sim: true, job: job("recording", { failed_takes: 0, cube_in_bin: false }) });
  expect(within(screen.getByRole("dialog")).getByText(/not kept/)).toBeTruthy();
});
test("Stop stays, and says that it discards the episode", async () => {
  await show(recording);
  await userEvent.click(button("Stop and discard"));
  expect(sent).toEqual([{ type: "STOP", args: {} }]);
});

const press = (key: string, target: Element = document.body) => act(async () => { fireEvent.keyDown(target, { key, code: key }); });
test("the whole recording runs from the keyboard", async () => {
  await show(ready);
  await press("Enter");
  await become(recording);
  await press("ArrowRight");
  expect(sent.map(({ args }) => args.expected_phase_token)).toEqual(["t-ready", "t-recording"]);
  await press("ArrowLeft");
  expect(screen.getByRole("dialog", { name: /Redo/ })).toBeTruthy();
  await press("Enter");
  await press("Escape");
  expect(sent).toHaveLength(2); // a dialog takes the keys
});
test("Escape asks to finish", async () => {
  await show(ready);
  await press("Escape");
  expect(screen.getByRole("dialog", { name: /Finish/ })).toBeTruthy();
});
test("Enter on a focused button does not advance, and a held key counts once", async () => {
  await show(ready);
  await press("Enter", screen.getByRole("button", { name: "Hide panel" }));
  await act(async () => { fireEvent.keyDown(document.body, { key: "Enter", repeat: true }); });
  expect(sent).toEqual([]);
});
test("on other pages the recording goes on, is named, and keys do nothing", async () => {
  await show(recording);
  await act(async () => { location.hash = "#/settings"; window.dispatchEvent(new HashChangeEvent("hashchange")); });
  await press("Enter");
  expect(sent).toEqual([]);
  expect(screen.getByRole("link", { name: /Recording episode 2 of 3/ }).getAttribute("href")).toBe("#/record");
});

test("the strip shows every episode and marks problems", async () => {
  const last = { index: 0, frames: 600, wall_s: 20, dup_frames: 60, late_ticks: 0, max_tick_late_ms: 0, camera_wait_max_ms: 0, timing_ok: false, still_joints: ["jaw.pos"] };
  await show({ state: "RESETTING", job: job("ready", { last_episode: last }) });
  const strip = screen.getByRole("list", { name: "Episodes" });
  expect(within(strip).getAllByRole("listitem").map((item) => item.getAttribute("aria-label"))).toEqual([
    "Episode 1: saved, with a problem", "Episode 2: next", "Episode 3: not recorded yet"]);
  expect(screen.getByText(/60 of 600 camera frames repeated/)).toBeTruthy();
  expect(screen.getByText("Gripper did not move.")).toBeTruthy();
});
test("a note of the agent is shown while recording", async () => {
  await show({ ...ready, message: "The cube was not in the bin, so this episode was not kept." });
  expect(screen.getByText("The cube was not in the bin, so this episode was not kept.")).toBeTruthy();
});
test("the result names the dataset, and Record more adds to it", async () => {
  await show({ state: "SAVING", job: job("finalizing", { dataset: "old-set" }) });
  await become({ state: "IDLE", job: {} });
  const result = within(screen.getByRole("region", { name: "Recorded" }));
  expect(await result.findByText(/7 episodes in this dataset/)).toBeTruthy();
  expect(result.getByRole("link", { name: "Open the dataset" }).getAttribute("href")).toBe("#/datasets/id1");
  await userEvent.click(result.getByRole("button", { name: "Record more" }));
  expect(useForm.getState()).toMatchObject({ dataset: "old-set", append: true, dataset_id: "id1" });
  expect(screen.queryByRole("region", { name: "Recorded" })).toBeNull();
});
test("after a recording the form is ready for another one, without an error", async () => {
  setForm({ dataset: "old-set", task: "Move it" });
  await show({ state: "SAVING", job: job("finalizing", { dataset: "old-set" }) });
  await become({ state: "IDLE", job: {} });
  await waitFor(() => expect((screen.getByLabelText("Name") as HTMLInputElement).value).not.toBe("old-set"));
  expect(screen.queryByText("A dataset with this name exists.")).toBeNull();
  expect(screen.getByRole("region", { name: "Recorded" })).toBeTruthy();
});
test("a recording without an episode says that nothing was saved", async () => {
  await show({ state: "SAVING", job: job("finalizing") });
  await become({ state: "IDLE", job: {} });
  expect(await screen.findByText("Nothing was saved.")).toBeTruthy();
});
test("a list that cannot be read does not claim that nothing was saved", async () => {
  await show({ state: "SAVING", job: job("finalizing") });
  vi.stubGlobal("fetch", vi.fn(async () => { throw new TypeError("offline"); }));
  await become({ state: "IDLE", job: {} });
  await settle();
  expect(screen.getByRole("region", { name: "Recorded" })).toBeTruthy();
  expect(screen.queryByText("Nothing was saved.")).toBeNull();
});
test("a stopped rehearsal no longer says that nothing is recorded", async () => {
  setForm({ task: "x" });
  await show();
  await userEvent.click(button("Rehearse"));
  await become({ state: "TELEOP", job: { phase: "follow" } });
  expect(dock().getByText("Nothing is recorded.")).toBeTruthy();
  await become({ state: "IDLE", job: {} });
  expect(dock().queryByText("Nothing is recorded.")).toBeNull();
});
test("an emergency stop during a recording shows no result", async () => {
  await show(recording);
  await become({ state: "ESTOP", job: {} });
  expect(screen.queryByRole("region", { name: "Recorded" })).toBeNull();
});
test("a recording that ends in ESTOP or ERROR refreshes the dataset list once from any page", async () => {
  location.hash = "#/operate";
  await show(recording);
  const reads = () => vi.mocked(fetch).mock.calls.filter(([path]) => path === "/api/datasets").length;
  const before = reads();
  datasets = [old, { ...old, name: "new-set", dataset_id: "id2", recording_status: "incomplete", episodes: 1 }];
  await become({ state: "ESTOP", job: {} });
  await become({ state: "ESTOP", job: {} });
  await waitFor(() => expect(reads() - before).toBe(1));
  expect(useRecording.getState().datasets.map((d) => d.name)).toContain("new-set");
  expect(useRecording.getState().result).toBeNull();

  // Finalization finishing after ERROR also refreshes once when job.dataset clears.
  await become(recording);
  const beforeErr = reads();
  await become({ state: "ERROR", job: job("finalizing") });
  expect(reads() - beforeErr).toBe(0);
  await become({ state: "ERROR", job: {} });
  await become({ state: "ERROR", job: {} });
  await waitFor(() => expect(reads() - beforeErr).toBe(1));
  expect(useRecording.getState().result).toBeNull();
});
test("the main button rests a moment after its meaning changed", async () => {
  await show(recording);
  await become({ state: "SAVING", job: job("saving") });
  expect(button("Queue next").disabled).toBe(true);
  await settle();
  expect(button("Queue next").disabled).toBe(false);
});
test("the running time stands still while the agent does not answer", async () => {
  await show({ ...recording, job: job("recording", { timer_running: true }) });
  await waitFor(() => expect(screen.getByText(/^3\.[1-9] /)).toBeTruthy());
  act(() => usePanel.setState({ link: "lost" }));
  const shown = screen.getByText(/last known/).textContent;
  expect(parseFloat(shown!)).toBeGreaterThan(3); // not back to what the agent said last
  await act(() => new Promise((done) => setTimeout(done, 350)));
  expect(screen.getByText(/last known/).textContent).toBe(shown);
  act(() => usePanel.setState({ link: "open" }));
  await waitFor(() => expect(screen.queryByText(/last known/)).toBeNull());
});
test("without a picture nothing is recorded, and it says so before it is pressed", async () => {
  await show({ camera: { ...status().camera, problem: "unplugged" } });
  await type("Task", "Move it");
  expect(button("Start recording")).toBeDisabled();
  expect(dock().getAllByText("No camera gives a picture.").length).toBeGreaterThan(0);
});
test("a second camera without a picture stops the start too, by its name", async () => {
  await show({ cameras: { ...front, wrist: { ...Object.values(front)[0]!, primary: false, problem: "no frames" } } as never });
  await type("Task", "Move it");
  expect(button("Start recording")).toBeDisabled();
  expect(dock().getAllByText("No picture from wrist.").length).toBeGreaterThan(0);
});

test("the frames of the running episode are counted", async () => {
  await show(recording);
  expect(screen.getByText("90 frames")).toBeTruthy();
  act(() => usePanel.setState({ link: "lost" }));
  expect(screen.queryByText("90 frames")).toBeNull(); // more may have been taken since
  act(() => usePanel.setState({ link: "open" }));
  await become(ready);
  expect(screen.queryByText("90 frames")).toBeNull(); // the last count is not one of this moment
});
test("the rest pose can be saved without leaving the page", async () => {
  const rest = { available: true, valid: false, saved_at: null, positions: {} };
  await show({ state: "IDLE", rest });
  await userEvent.click(screen.getByRole("button", { name: "Save rest pose" }));
  expect(sent).toEqual([]); // asks first
  await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Save this pose" }));
  expect(sent).toEqual([{ type: "rest_save", args: {} }]);
  await become({ state: "IDLE", rest: { ...rest, valid: true } });
  expect(screen.getByRole("button", { name: "Save rest pose" })).toBeTruthy(); // the pose can be changed
  await become({ state: "IDLE", sim: true, rest });
  expect(screen.queryByRole("button", { name: "Save rest pose" })).toBeNull();
  await become({ state: "DISCONNECTED", rest });
  expect(screen.queryByRole("button", { name: "Save rest pose" })).toBeNull();
});
