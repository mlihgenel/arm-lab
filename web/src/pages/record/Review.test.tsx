import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test, vi } from "vitest";
import { App } from "../../App";
import { live } from "../../api/live";
import { resetConfig } from "../../state/config";
import { usePanel } from "../../state/panel";
import { resetRecording } from "../../state/recording";
import { ack, front, json, resetPanel, robot, screenWidth, status } from "../../test/panel";

vi.mock("../../stage/loadRenderer", () => ({ loadRenderer: async () => null }));
type Over = Parameters<typeof status>[0];
let sent: { type: string; args: Record<string, unknown> }[];
let asked: string[];
let pictures: () => Response;

function packed(times: number[], frames: string[]) {
  const bytes = [JSON.stringify({ times }), ...frames].flatMap((part) => [0, 0, 0, part.length, ...new TextEncoder().encode(part)]);
  return new Response(new Uint8Array(bytes));
}
beforeEach(() => {
  localStorage.clear();
  screenWidth(1366);
  location.hash = "#/record";
  sent = []; asked = [];
  pictures = () => packed([0, 0.05, 0.1], ["a", "b", "c"]);
  resetConfig();
  resetRecording();
  let made = 0;
  URL.createObjectURL = vi.fn(() => `blob:${made++}`);
  URL.revokeObjectURL = vi.fn();
  vi.spyOn(live, "camera").mockReturnValue(() => {});
  vi.spyOn(live, "joints").mockReturnValue(() => {});
  vi.stubGlobal("fetch", vi.fn(async (path: string, init?: RequestInit) => {
    if (path === "/api/robot") return json(robot);
    if (path === "/api/config") return json({ generation: 1, mode: "run", recording_unavailable: null, cameras: {}, loop: { record_hz: 30 } });
    if (path === "/api/datasets") return json({ datasets: [] });
    if (path.startsWith("/api/record/take")) { asked.push(path); return pictures(); }
    if (path !== "/api/cmd") return json({ ok: true });
    const { type, args } = JSON.parse(String(init!.body));
    sent.push({ type, args });
    return ack(type);
  }));
});
const base: Over = { cameras: front, host: { disk_free_gb: 50 } };
async function show(over: Over = {}) {
  resetPanel({ ...base, ...over });
  render(<App />);
  await act(async () => {});
}
const become = (over: Over) => act(async () => usePanel.setState({ status: status({ ...base, ...over }) }));
const good = { index: 1, frames: 600, wall_s: 20, dup_frames: 0, late_ticks: 0, timing_ok: true, still_joints: [], success: null };
const job = (phase: string, more: object = {}) => ({ dataset: "new-set", task: "Move it", phase, phase_token: `id:1:${phase}`, episode: 1,
  episodes_total: 3, episodes_saved: 1, frame: 90, min_frames_to_save: 30, elapsed_s: 3, duration_s: null, timer_running: false, ...more });
const review = (more: object = {}): Over => ({ state: "RESETTING", job: job("review", { take: { ...good, ...more } }) });
const recording: Over = { state: "RECORDING", job: job("recording") };
const dock = () => within(screen.getByRole("group", { name: "Controls" }));
const button = (name: string) => dock().getByRole("button", { name }) as HTMLButtonElement;
const settle = () => act(() => new Promise((done) => setTimeout(done, 850)));
const press = (key: string) => act(async () => { fireEvent.keyDown(document.body, { key, code: key }); });
const token = { expected_phase_token: "id:1:review" };

test("the take plays at once, again and again, and can be paused", async () => {
  await show(review());
  const picture = await screen.findByRole("img", { name: "Episode 2, as recorded" }) as HTMLImageElement;
  expect(asked).toEqual(["/api/record/take?token=id%3A1%3Areview"]);
  const seen = new Set<string>();
  await waitFor(() => { seen.add(picture.getAttribute("src")!); expect(seen.size).toBe(3); }, { interval: 5 });
  await userEvent.click(screen.getByRole("button", { name: "Pause" }));
  const still = picture.getAttribute("src");
  await act(() => new Promise((done) => setTimeout(done, 250)));
  expect(picture.getAttribute("src")).toBe(still);
  expect(screen.getByRole("button", { name: "Play" })).toBeTruthy();
  await become({ state: "SAVING", job: job("saving") });
  expect(URL.revokeObjectURL).toHaveBeenCalledTimes(3);
});
test("the decision does not wait for the pictures", async () => {
  pictures = () => new Response(new ReadableStream()); // never ends
  await show(review());
  await settle();
  await userEvent.click(button("Keep"));
  expect(sent).toEqual([{ type: "record_next", args: token }]);
});
test("Redo in a review discards without a second question", async () => {
  await show(review());
  await settle();
  await userEvent.click(button("Redo"));
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(sent).toEqual([{ type: "record_rerecord", args: token }]);
});
test("Enter keeps and the left arrow takes it again", async () => {
  await show(review());
  await settle();
  await press("Enter");
  await press("ArrowLeft");
  expect(sent.map(({ type }) => type)).toEqual(["record_next", "record_rerecord"]);
});
test("a key meant for the running episode decides nothing about the take", async () => {
  await show(recording);
  await become(review());
  await press("ArrowLeft");
  await press("Enter");
  expect(button("Redo").disabled).toBe(true);
  expect(button("Keep").disabled).toBe(true);
  expect(sent).toEqual([]);
});
test("finishing asks what happens to the take", async () => {
  await show(review());
  await settle();
  await userEvent.click(button("Finish recording"));
  await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Keep it and finish" }));
  await userEvent.click(button("Finish recording"));
  await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Discard it and finish" }));
  expect(sent).toEqual([{ type: "record_stop", args: token }, { type: "record_stop", args: { ...token, keep: false } }]);
});
test("an ordinary finish offers no discard", async () => {
  await show(recording);
  await userEvent.click(button("Finish recording"));
  expect(screen.queryByRole("button", { name: "Discard it and finish" })).toBeNull();
});
test("what is wrong with the take is named", async () => {
  await show(review({ timing_ok: false, dup_frames: 90, still_joints: ["pan.pos"] }));
  expect(screen.getByText("20.0 s, 600 frames")).toBeTruthy();
  expect(screen.getByText("90 of 600 camera frames repeated.")).toBeTruthy();
  expect(screen.getByText("Shoulder pan did not move.")).toBeTruthy();
});
test.each([
  ["the preview is off", () => packed([], []), "There is no preview: it is off while recording."],
  ["the answer is lost", () => { throw new TypeError("lost"); }, "The preview could not be read."],
] as [string, () => Response, string][])("without pictures it says so, and the decision stays: %s", async (_, answer, words) => {
  pictures = answer;
  await show(review());
  expect(await screen.findByText(words)).toBeTruthy();
  await settle();
  expect(button("Keep").disabled).toBe(false);
});
test("review is on for a new recording, can be switched off, and is remembered", async () => {
  await show();
  const box = () => screen.getByRole("checkbox", { name: /Show each episode before it is saved/ }) as HTMLInputElement;
  expect(box().checked).toBe(true);
  await userEvent.click(box());
  await userEvent.type(screen.getByLabelText("Task"), "Move it");
  await userEvent.click(button("Start recording"));
  expect(sent[0]!.args.review).toBe(false);
  expect(JSON.parse(localStorage.getItem("armlab.recordForm")!).review).toBe(false);
});
test("discarded takes are counted", async () => {
  await show({ state: "RESETTING", job: job("ready", { redone: 2 }) });
  expect(screen.getByText("2 episodes redone")).toBeTruthy();
});
test("a rehearsal in the simulation tells when the object was in its place", async () => {
  await show({ sim: true, sim_success: false });
  const length = screen.getByLabelText("Length");
  await userEvent.clear(length);
  await userEvent.type(length, "1");
  await userEvent.type(screen.getByLabelText("Task"), "Move it");
  await userEvent.click(button("Rehearse"));
  await become({ sim: true, state: "TELEOP", sim_success: false, job: { phase: "follow" } });
  await act(() => new Promise((done) => setTimeout(done, 300)));
  await become({ sim: true, state: "TELEOP", sim_success: true, job: { phase: "follow" } });
  await waitFor(() => expect(dock().getByText(/^The object was in its place after 0\.\d s\.$/)).toBeTruthy(), { timeout: 2500 });
});
test.each([[900, "a narrow window"], [1366, "a panel that was hidden"]])("the take is shown although the panel was closed: %s px, %s", async (width) => {
  screenWidth(width);
  await show(recording);
  if (width === 1366) await userEvent.click(screen.getByRole("button", { name: "Hide panel" }));
  expect(screen.getByRole("button", { name: "Show panel" })).toBeTruthy();
  await become(review());
  expect(await screen.findByRole("img", { name: "Episode 2, as recorded" })).toBeTruthy();
  await userEvent.click(screen.getByRole("button", { name: "Hide panel" })); // it can still be put away
  expect(screen.queryByRole("img", { name: "Episode 2, as recorded" })).toBeNull();
  await become({ state: "RESETTING", job: job("ready") });
  expect(screen.getByRole("button", { name: "Show panel" })).toBeTruthy();
  await become({ state: "RESETTING", job: job("review", { take: good, phase_token: "id:2:review" }) });
  expect(await screen.findByRole("img", { name: "Episode 2, as recorded" })).toBeTruthy();
});
test("Discard takes the place of Cancel in an open question: it cannot be pressed at once", async () => {
  await show(recording);
  await settle();
  await userEvent.click(button("Finish recording"));
  await become(review());
  const discard = () => within(screen.getByRole("dialog")).getByRole("button", { name: "Discard it and finish" }) as HTMLButtonElement;
  expect(discard().disabled).toBe(true);
  await settle();
  expect(discard().disabled).toBe(false);
});
test("a press goes with the phase that was on the screen, not with one that just arrived", async () => {
  await show(recording);
  await settle();
  await act(async () => {
    usePanel.setState({ status: status({ ...base, ...review() }) }); // not drawn yet
    fireEvent.keyDown(document.body, { key: "Enter", code: "Enter" });
  });
  expect(sent).toEqual([{ type: "record_next", args: { expected_phase_token: "id:1:recording" } }]);
});
test("an episode can be ended once it is long enough to be kept, not before", async () => {
  await show({ state: "RECORDING", job: job("recording", { frame: 29 }) } as Over);
  await settle();
  expect(button("End episode").disabled).toBe(true);
  await act(async () => { fireEvent.keyDown(document.body, { key: "ArrowRight", code: "ArrowRight" }); });
  expect(sent).toEqual([]);
  await become({ state: "RECORDING", job: job("recording", { frame: 30 }) } as Over);
  expect(button("End episode").disabled).toBe(false);
});
