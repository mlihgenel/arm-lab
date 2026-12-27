import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeAll, beforeEach, expect, test, vi } from "vitest";
import { App } from "../../App";
import { EPISODE_PAGE } from "../../api/episodes";
import { live } from "../../api/live";
import { loadRenderer } from "../../stage/loadRenderer";
import { resetRecording } from "../../state/recording";
import { ack, json, resetPanel, robot, screenWidth } from "../../test/panel";

vi.mock("../../stage/loadRenderer", () => ({ loadRenderer: vi.fn() }));
const renderer = { attach: vi.fn(), detach: vi.fn(), setSafeArea: vi.fn(), setView: vi.fn(), setLive: vi.fn(), key: vi.fn(() => false), setJoints: vi.fn(), setTable: vi.fn(), turnGripper: vi.fn(), markJoint: vi.fn() };

const FPS = 30;
const row = (index: number, over = {}) => ({ index, length: 60 + index, duration_s: (60 + index) / FPS, task: "pick", problems: [] as string[], success: null as boolean | null, ...over });
let rows: ReturnType<typeof row>[];
let cameras: string[];
let joints: string[];
let answers: Record<string, (path: string) => Response | Promise<Response>>;
let asked: string[];
let made: string[];
let gone: string[];

const detail = (index: number) => {
  const { length } = rows[index]!;
  const t = Array.from({ length }, (_, frame) => frame / FPS);
  return { ...rows[index], fps: FPS, cameras, joints, source: "real", gripper_turn: 0, t, action: t.map((_, i) => [index * 100 + i, 50]), state: t.map((_, i) => [index * 100 + i - 1, i === 3 ? null : 49]) };
};
const frames = (index: number) => {
  const { t, action, state } = detail(index);
  return new Response(new Float32Array(t.flatMap((at, i) => [at, ...action[i]!, ...state[i]!.map((value) => value ?? NaN)])).buffer);
};
const number = (path: string) => Number(/episodes\/(\d+)/.exec(path)![1]);

beforeAll(async () => { await import("./Episodes"); }); // the page is loaded when it is opened first
beforeEach(() => {
  localStorage.clear();
  screenWidth(1366);
  resetPanel({});
  resetRecording();
  vi.clearAllMocks();
  vi.mocked(loadRenderer).mockResolvedValue(renderer as never);
  rows = [row(0), row(1, { problems: ["timing"] }), row(2, { success: false })];
  cameras = ["front", "wrist"];
  joints = ["pan.pos", "jaw.pos"];
  asked = []; made = []; gone = [];
  answers = {};
  URL.createObjectURL = vi.fn(() => { made.push(`blob:${made.length}`); return made.at(-1)!; });
  URL.revokeObjectURL = vi.fn((url: string) => { gone.push(url); });
  vi.spyOn(live, "joints").mockReturnValue(() => {});
  vi.spyOn(HTMLMediaElement.prototype, "play").mockImplementation(async () => {});
  vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
  vi.stubGlobal("fetch", vi.fn(async (path: string) => {
    asked.push(path);
    const [route, query] = path.split("?");
    const own = Object.keys(answers).find((part) => path.includes(part));
    if (own) return answers[own]!(path);
    if (route === "/api/robot") return json(robot);
    if (route === "/api/datasets") return json({ datasets: [{ name: "pencil", dataset_id: "a/b" }] });
    if (route === "/api/assistant/proposals") return json({ proposals: [] });
    if (route === "/api/episodes") {
      const around = rows.findIndex(({ index }) => index === Number(new URLSearchParams(query).get("around")));
      const offset = Math.max(0, Math.floor(around / EPISODE_PAGE) * EPISODE_PAGE);
      return json({ total: rows.length, offset, fps: FPS, cameras, quality_known: true, episodes: rows.slice(offset, offset + EPISODE_PAGE) });
    }
    if (route?.endsWith("/clip")) return new Response(new Blob(["mp4"], { type: "video/mp4" }));
    if (route?.endsWith("/frames")) return frames(number(path));
    if (route?.startsWith("/api/episodes/")) return json(detail(number(path)));
    if (route === "/api/estop") return ack("estop");
    return json({ ok: true });
  }));
});

const settle = () => act(async () => { for (let i = 0; i < 20; i++) await Promise.resolve(); await new Promise((done) => setTimeout(done, 0)); });
async function open(episode = 1) {
  location.hash = `#/datasets/a%2Fb/episodes/${episode}`;
  const page = render(<App />);
  await screen.findByRole("heading", { name: `Episode ${episode}` });
  await settle();
  return page;
}
const slider = () => screen.getByRole<HTMLInputElement>("slider", { name: "Time" });
const videos = () => [...document.querySelectorAll("video")];
const ready = () => videos().forEach((video) => fireEvent.loadedMetadata(video));
const shown = () => renderer.setJoints.mock.lastCall![0] as { follower: Record<string, number>; leader: Record<string, number> };

test("one timeline drives video, arm and charts", async () => {
  await open();
  ready();
  fireEvent.change(slider(), { target: { value: "30" } });
  for (const video of videos()) expect(Math.floor(video.currentTime * FPS)).toBe(30);
  expect(videos()).toHaveLength(2);
  expect(shown()).toEqual({ follower: { pan: 29, jaw: 49 }, leader: { pan: 30, jaw: 50 } });
  const chart = screen.getByRole("figure", { name: "Shoulder pan" });
  expect(chart).toHaveTextContent("29.0°");
  expect(chart).toHaveTextContent("30.0°");
  expect(chart.querySelector("[data-cursor]")).toHaveAttribute("data-cursor", (30 / FPS).toFixed(3));
  expect(screen.getByText("1.00 / 1.97 s")).toBeVisible();
});

test("clicking a chart seeks", async () => {
  await open();
  const plot = screen.getByRole("figure", { name: "Gripper" }).querySelector<HTMLElement>("[data-plot]")!;
  plot.getBoundingClientRect = () => ({ left: 100, width: 590, top: 0, height: 80, right: 690, bottom: 80 }) as DOMRect;
  fireEvent.pointerDown(plot, { clientX: 100 + 200, button: 0, pointerId: 1 });
  expect(slider().value).toBe("20"); // 60 frames: 59 steps of 10 px
  fireEvent.pointerMove(plot, { clientX: 100 + 300, buttons: 1, pointerId: 1 });
  expect(slider().value).toBe("30");
  fireEvent.pointerMove(plot, { clientX: 100 + 400, buttons: 0, pointerId: 1 });
  expect(slider().value).toBe("30"); // only while it is pressed
});

test("the arm plays while the clip is being made", async () => {
  answers["/clip"] = () => new Promise(() => {});
  await open();
  expect(screen.getAllByText("Preparing the video…")).toHaveLength(2);
  await userEvent.click(screen.getByRole("button", { name: "Play" }));
  await waitFor(() => expect(Number(slider().value)).toBeGreaterThan(1));
  expect(shown().leader.pan).toBe(Number(slider().value));
  await userEvent.click(screen.getByRole("button", { name: "Pause" }));
  expect(screen.getByRole("button", { name: "Play" })).toBeVisible();
});

test("a clip is asked for again until it is made, and no longer than it is wanted", async () => {
  let asks = 0;
  answers["camera=front"] = () => (++asks < 3 ? json({ preparing: true }, 202) : new Response(new Blob(["mp4"])));
  answers["camera=wrist"] = () => json({ preparing: true }, 202);
  const page = await open();
  expect(screen.getAllByText("Preparing the video…")).toHaveLength(2);
  await waitFor(() => expect(videos()).toHaveLength(1), { timeout: 3000 });
  expect(asks).toBe(3);
  page.unmount();
  const before = asked.length;
  await act(() => new Promise((done) => setTimeout(done, 900)));
  expect(asked).toHaveLength(before);
});

test("the cameras are both asked for, by their names", async () => {
  await open(2);
  const clips = asked.filter((path) => path.includes("/clip"));
  expect(clips).toEqual(["/api/episodes/1/clip?dataset_id=a%2Fb&camera=front", "/api/episodes/1/clip?dataset_id=a%2Fb&camera=wrist"]);
});

test("a late answer of the previous episode is dropped", async () => {
  let late!: (answer: Response) => void;
  answers["/api/episodes/0?"] = () => new Promise((done) => { late = done; });
  location.hash = "#/datasets/a%2Fb/episodes/1";
  render(<App />);
  await screen.findByRole("button", { name: /Episode 2/ });
  await userEvent.click(screen.getByRole("button", { name: /Episode 2/ }));
  await screen.findByRole("heading", { name: "Episode 2" });
  await settle();
  expect(shown().leader.pan).toBe(100);
  await act(async () => late(json(detail(0))));
  await settle();
  expect(screen.getByRole("heading", { name: "Episode 2" })).toBeVisible();
  expect(shown().leader.pan).toBe(100);
});

test("another episode starts at its beginning, paused, with nothing of the one before", async () => {
  await open();
  fireEvent.change(slider(), { target: { value: "40" } });
  answers["/api/episodes/1"] = () => new Promise(() => {});
  fireEvent.keyDown(document.body, { key: "ArrowDown" });
  await screen.findByRole("heading", { name: "Episode 2" });
  expect(slider().value).toBe("0");
  expect(videos()).toHaveLength(0);
  expect(screen.queryByRole("figure", { name: "Gripper" })).toBeNull();
  delete answers["/api/episodes/1"];
  fireEvent.keyDown(document.body, { key: "ArrowDown" });
  await screen.findByRole("heading", { name: "Episode 3" });
  await settle();
  expect(slider().value).toBe("0");
});

test("Space is still the emergency stop", async () => {
  await open();
  slider().focus();
  fireEvent.keyDown(slider(), { code: "Space", key: " " });
  await settle();
  expect(asked).toContain("/api/estop");
  expect(screen.getByRole("button", { name: "Play" })).toBeVisible();
});

test("the keys play, step and choose", async () => {
  await open(2);
  const press = (key: string, shiftKey = false, target: Element = document.body) => fireEvent.keyDown(target, { key, shiftKey });
  press("ArrowRight");
  press("ArrowRight", true);
  expect(slider().value).toBe("31");
  press("ArrowLeft", false, slider()); // one frame, not one for the slider and one for the page
  expect(slider().value).toBe("30");
  press("ArrowLeft", true);
  expect(slider().value).toBe("0");
  press("k");
  expect(screen.getByRole("button", { name: "Pause" })).toBeVisible();
  press("K");
  expect(screen.getByRole("button", { name: "Play" })).toBeVisible();
  press("ArrowUp");
  expect(await screen.findByRole("heading", { name: "Episode 1" })).toBeVisible();
  press("ArrowUp"); // there is none before it
  expect(screen.getByRole("heading", { name: "Episode 1" })).toBeVisible();
  expect(location.hash).toBe("#/datasets/a%2Fb/episodes/1");
});

test("a key that something else took does nothing here, and one that is taken here does not scroll", async () => {
  await open(2);
  expect(fireEvent.keyDown(document.body, { key: "ArrowRight" })).toBe(false); // prevented
  renderer.key.mockReturnValueOnce(true); // the 3D view turned
  fireEvent.keyDown(screen.getByRole("img", { name: /3D view/ }), { key: "ArrowRight" });
  expect(slider().value).toBe("1");
  const dialog = document.body.appendChild(document.createElement("dialog"));
  dialog.setAttribute("open", "");
  fireEvent.keyDown(document.body, { key: "ArrowRight" });
  fireEvent.keyDown(document.body, { key: "ArrowDown" });
  dialog.remove();
  expect(slider().value).toBe("1");
  expect(screen.getByRole("heading", { name: "Episode 2" })).toBeVisible();
});

test("while the joint values are read it says so", async () => {
  answers["/api/episodes/0/frames"] = () => new Promise(() => {});
  await open();
  expect(screen.getByText("Reading the joint values…")).toBeVisible();
  expect(slider()).toBeEnabled();
});

test("a key with Ctrl or ⌘ is left to the browser", async () => {
  await open();
  fireEvent.keyDown(document.body, { key: "k", metaKey: true });
  fireEvent.keyDown(document.body, { key: "ArrowRight", ctrlKey: true });
  expect(slider().value).toBe("0");
  expect(screen.getByRole("button", { name: "Play" })).toBeVisible();
});

test("blob addresses are released", async () => {
  const page = await open();
  expect(made).toHaveLength(2);
  fireEvent.keyDown(document.body, { key: "ArrowDown" });
  await screen.findByRole("heading", { name: "Episode 2" });
  await settle();
  expect(made).toHaveLength(4);
  expect(gone).toEqual(made.slice(0, 2));
  page.unmount();
  expect(gone.toSorted()).toEqual(made.toSorted());
});

test("a video that cannot be shown says why, and the rest is there", async () => {
  answers["camera=wrist"] = () => json({ error: "The video file is missing." }, 400);
  await open();
  expect(screen.getByText("The video file is missing.")).toBeVisible();
  expect(videos()).toHaveLength(1);
  expect(screen.getByRole("figure", { name: "Gripper" })).toBeVisible();
  delete answers["camera=wrist"];
  await userEvent.click(screen.getByRole("button", { name: "Try again" }));
  await settle();
  expect(videos()).toHaveLength(2);
});

test("a dataset that cannot be opened says why", async () => {
  answers["/api/episodes?"] = () => json({ error: "This dataset is being recorded. Open it afterwards." }, 409);
  location.hash = "#/datasets/a%2Fb/episodes/1";
  render(<App />);
  expect(await screen.findByText("This dataset is being recorded. Open it afterwards.")).toBeVisible();
  expect(within(screen.getByRole("main")).getByRole("link", { name: "Datasets" })).toHaveAttribute("href", "#/datasets/a%2Fb");
});

test("an episode whose joint data is damaged still shows its video", async () => {
  answers["/api/episodes/0?"] = () => json({ error: "The joint data file is missing or damaged." }, 400);
  await open();
  expect(screen.getByText("The joint data file is missing or damaged.")).toBeVisible();
  expect(videos()).toHaveLength(2);
  expect(slider()).toBeEnabled();
});

test("what is wrong with an episode stands in the list and beside it", async () => {
  await open(2);
  const list = screen.getByRole("navigation", { name: "Episodes" });
  expect(within(list).getByRole("button", { name: /Episode 2.*Timing/ })).toHaveAttribute("aria-current", "true");
  expect(within(list).getByRole("button", { name: /Episode 3.*Not in the bin/ })).toBeVisible();
  expect(screen.getByRole("note")).toHaveTextContent("Some frames came late or are missing.");
});

test("an episode is thrown away on the dataset's page, with its number", async () => {
  await open(2);
  expect(screen.getByRole("link", { name: "Delete episode…" })).toHaveAttribute("href", "#/datasets/a%2Fb/delete/2");
});

test("an episode that is not there says so", async () => {
  location.hash = "#/datasets/a%2Fb/episodes/9";
  render(<App />);
  expect(await screen.findByText("There is no episode 9.")).toBeVisible();
});

test("joints of another robot are drawn as charts only", async () => {
  joints = ["left.pos", "jaw.pos"];
  await open();
  expect(screen.getByText("Recorded with other joints than this arm has.")).toBeVisible();
  expect(screen.getByRole("figure", { name: "left" })).toBeVisible();
  expect(renderer.attach).not.toHaveBeenCalled();
});

test("a recording without one of the arm's joints is not drawn as if it knew it", async () => {
  joints = ["pan.pos"];
  answers["/api/episodes/0/frames"] = () => new Response(new Float32Array(60 * 3).buffer);
  await open();
  expect(screen.getByText("Recorded with other joints than this arm has.")).toBeVisible();
});

test("a value that is missing at first does not show the pose of the page before", async () => {
  answers["/api/episodes/0/frames"] = () => new Response(new Float32Array(60 * 5).fill(NaN).buffer);
  const page = await open();
  // Both arms are put in the middle, the see-through one too, and then nothing is told of it.
  expect(renderer.setJoints.mock.calls[0]![0]).toEqual({ follower: { pan: 0, jaw: 0 }, leader: { pan: 0, jaw: 0 } });
  expect(renderer.setJoints.mock.calls[1]![0]).toEqual({ follower: { pan: 0, jaw: 0 }, leader: {} });
  page.unmount();
  expect(shown()).toEqual({ follower: { pan: 0, jaw: 0 }, leader: {} });
});

test("the 3D view does not mix with the arm of now", async () => {
  const page = await open();
  expect(live.joints).not.toHaveBeenCalled();
  expect(renderer.setTable).toHaveBeenLastCalledWith(null);
  expect(renderer.setLive).toHaveBeenLastCalledWith(true); // the command is shown, whether an arm is connected or not
  page.unmount();
  expect(renderer.setLive).toHaveBeenLastCalledWith(false);
  expect(shown()).toEqual({ follower: { pan: 0, jaw: 0 }, leader: {} }); // not the pose of the recording
  expect(renderer.detach).toHaveBeenCalled();
});

test("the arm of the recording is framed by its own place, not by the panels of the page before", async () => {
  await open();
  await waitFor(() => expect(renderer.setSafeArea).toHaveBeenLastCalledWith({ top: 0, right: 0, bottom: 0, left: 0 }));
});

test("in simulation the gripper is turned as it was", async () => {
  answers["/api/episodes/0?"] = () => json({ ...detail(0), source: "sim", gripper_turn: 90 });
  await open();
  expect(renderer.turnGripper).toHaveBeenLastCalledWith(90);
});

test("a large dataset is shown page by page", async () => {
  rows = Array.from({ length: 450 }, (_, index) => row(index));
  await open(200);
  const list = within(screen.getByRole("navigation", { name: "Episodes" }));
  expect(list.getAllByRole("button", { name: /^Episode/ })).toHaveLength(200);
  expect(screen.queryByRole("button", { name: /^Before/ })).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "Next episode" })); // over the edge of the page
  await screen.findByRole("heading", { name: "Episode 201" });
  expect(screen.getByRole("button", { name: "Before: 1–200" })).toBeVisible();
  await userEvent.click(screen.getByRole("button", { name: "After: 401–450" }));
  await screen.findByRole("heading", { name: "Episode 401" });
  expect(screen.queryByRole("button", { name: /^After:/ })).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "Previous episode" }));
  await screen.findByRole("heading", { name: "Episode 400" });
  await userEvent.click(screen.getByRole("button", { name: "Before: 1–200" }));
  await screen.findByRole("heading", { name: "Episode 1" });
});
