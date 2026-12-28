import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { live } from "../api/live";
import { resetConfig, useConfig } from "../state/config";
import { usePanel } from "../state/panel";
import { setPrefs } from "../state/prefs";
import { forgetScenes } from "../state/scene3d";
import { ack, front, json, resetPanel, screenWidth, status } from "../test/panel";
import { StageLayout } from "../shell/StageLayout";
import { loadRenderer } from "./loadRenderer";
import { CameraStrip } from "./CameraStrip";
import { Stage } from "./Stage";

vi.mock("./loadRenderer", () => ({ loadRenderer: vi.fn() }));
const renderer = { attach: vi.fn(), detach: vi.fn(), setSafeArea: vi.fn(), setView: vi.fn(), setLive: vi.fn(), key: vi.fn(() => false), setJoints: vi.fn(), setTable: vi.fn(), turnGripper: vi.fn(), film: vi.fn(), setTries: vi.fn() };
const wrist = { wrist: { primary: false, age_ms: 10, problem: null, ready: true, preview_fps: null, source: null, size: null } };
let watch: ReturnType<typeof vi.spyOn>;
let shown: Set<string>;

afterEach(() => { vi.useRealTimers(); });
beforeEach(() => {
  forgetScenes(); resetConfig();
  localStorage.clear();
  setPrefs({ views: {}, recorded: false });
  screenWidth(1366);
  resetPanel({ cameras: { ...front, ...wrist } });
  vi.mocked(loadRenderer).mockResolvedValue(renderer as never);
  shown = new Set();
  vi.spyOn(live, "joints").mockReturnValue(() => {});
  watch = vi.spyOn(live, "camera").mockImplementation((camera) => {
    shown.add(camera);
    return () => { shown.delete(camera); };
  });
});
const page = (name: "operate" | "record" = "operate") =>
  <StageLayout cameras={<CameraStrip page={name} />}><Stage page={name} /></StageLayout>;
const open = async (name?: "operate" | "record") => { const made = render(page(name)); await act(async () => {}); return made; };
const main = () => screen.getByRole("region", { name: "Main view" });

const described = { scene: "cube", statics: [], bodies: [], cameras: {} };
const scenes = (answer: () => Response = () => json(described)) => {
  const fetch = vi.fn<(path: string) => Promise<Response>>(async () => answer());
  vi.stubGlobal("fetch", (path: string) => (path.startsWith("/api/scene3d/") ? fetch(path) : Promise.resolve(json({ rounds: [] })))); // the last test is asked for too
  return fetch;
};
test.each([
  ["operate", false, "3d"], ["operate", true, "3d"],
  ["record", false, "cam:front"], ["record", true, "3d"], // the simulated table is drawn in 3D
] as const)("%s, simulation %s: starts with %s", async (name, sim, view) => {
  scenes();
  resetPanel({ sim, sim_scene: sim ? "cube" : null, cameras: front });
  await open(name);
  expect(main().dataset.view).toBe(view);
});

test("the 3D view shows the table of the simulated scene, and none around the real arm", async () => {
  const fetch = scenes();
  resetPanel({ sim: true, sim_scene: "cube", sim_gripper_turn: 90, cameras: front });
  await open();
  expect(fetch.mock.calls.map(([path]) => path)).toEqual(["/api/scene3d/cube"]);
  expect(renderer.setTable).toHaveBeenLastCalledWith(described);
  expect(renderer.turnGripper).toHaveBeenLastCalledWith(90);
  await act(async () => usePanel.setState({ status: status({ cameras: front }) }));
  expect(renderer.setTable).toHaveBeenLastCalledWith(null);
  expect(renderer.turnGripper).toHaveBeenLastCalledWith(0);
});

test("two views of the same scene ask for it once", async () => {
  const fetch = scenes();
  resetPanel({ sim: true, sim_scene: "cube", cameras: front });
  render(<>{page()}{page()}</>);
  await act(async () => {});
  expect(fetch).toHaveBeenCalledTimes(1);
});

test("another version of a scene is asked for again, and the old one is not shown meanwhile", async () => {
  const fetch = scenes(() => json({ ...described, scene: "desk" }));
  const desk = (sim_scene_revision: string) => ({ sim: true, sim_scene: "desk", sim_scene_revision, cameras: front });
  resetPanel(desk("a"));
  await open();
  const newer = { ...described, scene: "desk", bodies: [{ id: "item-mug", geoms: [] }] };
  let answer: (response: Response) => void = () => {};
  fetch.mockImplementation(() => new Promise((done) => { answer = done; }));
  await act(async () => usePanel.setState({ status: status(desk("b")) }));
  expect(renderer.setTable).toHaveBeenLastCalledWith(null);
  await act(async () => answer(json(newer)));
  expect(renderer.setTable).toHaveBeenLastCalledWith(newer);
  expect(fetch).toHaveBeenCalledTimes(2);
});

test("without the description the arm is shown alone, and it is asked for again", async () => {
  vi.useFakeTimers();
  const fetch = scenes(() => new Response("", { status: 500 }));
  resetPanel({ sim: true, sim_scene: "pencil", cameras: front });
  render(page());
  await act(() => vi.advanceTimersByTimeAsync(10));
  expect(renderer.setTable).toHaveBeenLastCalledWith(null);
  fetch.mockImplementation(async () => json({ ...described, scene: "pencil" }));
  await act(() => vi.advanceTimersByTimeAsync(3100));
  expect(renderer.setTable).toHaveBeenLastCalledWith({ ...described, scene: "pencil" });
});

test("a simulated camera shows its recorded picture, whatever the current panel looks at", async () => {
  scenes();
  const camera = { preview: "normal", preview_view: "table", preview_stale: true, problem: null } as const;
  resetPanel({ sim: true, sim_scene: "cube", cameras: { front: { ...front.front, preview_fps: 14.6 } }, camera });
  await open();
  expect([...shown]).toEqual(["front"]);
  expect(screen.getByText("15 fps")).toBeTruthy();
});

test("clicking a tile swaps it with the main view, and the choice is kept", async () => {
  const { unmount } = await open();
  await userEvent.click(screen.getByRole("button", { name: "Show front large" }));
  expect(main().dataset.view).toBe("cam:front");
  unmount();
  const again = await open();
  expect(main().dataset.view).toBe("cam:front");
  await userEvent.click(screen.getByRole("button", { name: "Show 3D view large" }));
  expect(main().dataset.view).toBe("3d");
  again.unmount();
});

test("keys choose the view, but not while typing", async () => {
  render(<><input aria-label="name" />{page()}</>);
  await act(async () => {});
  await userEvent.keyboard("2");
  expect(main().dataset.view).toBe("cam:front");
  await userEvent.type(screen.getByLabelText("name"), "1");
  expect(main().dataset.view).toBe("cam:front");
  (document.activeElement as HTMLElement).blur();
  await userEvent.keyboard("1");
  expect(main().dataset.view).toBe("3d");
});

test("the cameras on the page are asked for, in the size they need, and only while connected", async () => {
  await open();
  expect([...shown].sort()).toEqual(["front", "wrist"]);
  expect(watch.mock.calls[0]![1]).toMatchObject({ width: 320 });
  act(() => usePanel.setState({ status: status({ state: "DISCONNECTED", cameras: { ...front, ...wrist } }) }));
  expect([...shown]).toEqual([]);
});

const eye = { on: null, pos: [0, 0, 1], right: [1, 0, 0], up: [0, 1, 0], fovy: 45, aspect: null };
const simulated = () => {
  scenes(() => json({ ...described, cameras: { "sim://scene": eye } }));
  const size = [640, 480] as [number, number];
  resetPanel({ sim: true, sim_scene: "cube", cameras: {
    front: { ...front.front, source: "sim://scene", size }, wrist: { ...wrist.wrist, source: "sim://unknown", size } } });
};

test("a simulated camera is drawn like the 3D view, and its recorded picture can be seen", async () => {
  const stop = vi.fn();
  renderer.film.mockReset().mockReturnValue(stop);
  simulated();
  await open();
  await userEvent.click(screen.getByRole("button", { name: "Show front large" }));
  expect(renderer.film).toHaveBeenLastCalledWith(expect.any(HTMLCanvasElement), eye, [640, 480]);
  expect([...shown]).toEqual(["wrist"]); // nobody knows where this one is: the picture of the agent
  stop.mockClear();
  await userEvent.click(screen.getByRole("button", { name: "Show recorded picture" }));
  expect(stop).toHaveBeenCalled();
  expect([...shown].sort()).toEqual(["front", "wrist"]);
  await userEvent.click(screen.getByRole("button", { name: "Show sharp picture" }));
  expect([...shown]).toEqual(["wrist"]);
});

test("a simulated camera is drawn also where the agent can make no picture", async () => {
  renderer.film.mockReset().mockReturnValue(() => {});
  simulated();
  vi.stubGlobal("fetch", vi.fn(async (path: string) => json(path === "/api/config" ? { preview_unavailable: "Pictures need OpenCV." } : { ...described, cameras: { "sim://scene": eye } })));
  const Config = () => { useConfig(); return null; };
  render(<><Config />{page()}</>);
  await waitFor(() => expect(renderer.film).toHaveBeenCalled());
  expect(screen.getAllByText("Pictures need OpenCV.")).toHaveLength(1); // the one of an unknown place
});

test("a simulated camera is not shown with values from before", async () => {
  renderer.film.mockReset().mockReturnValue(() => {});
  let moving = false;
  let tell = () => {};
  vi.spyOn(live, "isMoving").mockImplementation(() => moving);
  vi.spyOn(live, "onMoving").mockImplementation((changed) => { tell = changed; return () => {}; });
  simulated();
  await open();
  await userEvent.click(screen.getByRole("button", { name: "Show front large" }));
  expect(within(main()).getByText("Waiting for a picture…")).toBeTruthy();
  expect(within(main()).queryByRole("img")).toBeNull();
  moving = true;
  act(() => tell());
  expect(within(main()).queryByText("Waiting for a picture…")).toBeNull();
  expect(within(main()).getByRole("img")).toBeTruthy();
});

test("a simulated camera that stopped says so instead of being drawn", async () => {
  renderer.film.mockReset().mockReturnValue(() => {});
  simulated();
  act(() => usePanel.setState(({ status: now }) => ({ status: { ...now!, cameras: { front: { ...now!.cameras.front!, problem: "no frames" } } } })));
  await open();
  expect(renderer.film).not.toHaveBeenCalled();
  expect(screen.getByText("no frames")).toBeTruthy();
});

test("the real arm has only the pictures of its cameras", async () => {
  await open();
  await userEvent.click(screen.getByRole("button", { name: "Show front large" }));
  expect(screen.queryByRole("button", { name: "Show recorded picture" })).toBeNull();
});

test("the grid shows every view at once", async () => {
  await open();
  await userEvent.click(screen.getByRole("button", { name: "Grid" }));
  expect(screen.queryByRole("button", { name: /large/ })).toBeNull();
  expect(screen.getAllByRole("region", { name: /view|front|wrist/i })).toHaveLength(3);
  await userEvent.click(screen.getByRole("button", { name: "One view" }));
  expect(main().dataset.view).toBe("3d");
});

test("a silent camera offers Reopen", async () => {
  resetPanel({
    cameras: { front: { ...front.front, problem: "No picture for 3 s", ready: false } },
    camera: { preview: "normal", problem: "No picture for 3 s" },
  });
  const fetch = vi.fn(async () => ack("camera_reconnect"));
  vi.stubGlobal("fetch", fetch);
  await open();
  expect(screen.getByText("No picture for 3 s")).toBeTruthy();
  await userEvent.click(screen.getByRole("button", { name: "Reopen front" }));
  expect(fetch).toHaveBeenCalledWith("/api/cmd", expect.objectContaining({ body: expect.stringContaining("camera_reconnect") }));
});

test("a silent second camera offers Reopen, and only that one", async () => {
  resetPanel({ cameras: { front: front.front, wrist: { ...front.front, primary: false, problem: "no frames", ready: false } } });
  const fetch = vi.fn(async () => ack("camera_reconnect"));
  vi.stubGlobal("fetch", fetch);
  await open();
  expect(screen.queryByRole("button", { name: "Reopen front" })).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "Reopen wrist" }));
  expect(fetch).toHaveBeenCalledWith("/api/cmd", expect.objectContaining({ body: expect.stringContaining("camera_reconnect") }));
});

test("a second camera shows its live pictures, their rate and why there are none", async () => {
  const wrist = { ...front.front, primary: false, preview_fps: 14.6 };
  resetPanel({ cameras: { front: front.front, wrist } });
  const asked = vi.spyOn(live, "camera").mockReturnValue(() => {});
  await open();
  expect(asked.mock.calls.map(([name]) => name).sort()).toEqual(["front", "wrist"]);
  expect(screen.getByText("15 fps")).toBeTruthy();
  resetPanel({ cameras: { front: front.front, wrist }, camera: { preview: "off" } });
  expect(await screen.findAllByText("The live view is off.")).toHaveLength(2);
});

test("odd camera names work", async () => {
  const odd = 'front "x"/ü';
  resetPanel({ cameras: { [odd]: front.front } });
  await open();
  await userEvent.click(screen.getByRole("button", { name: `Show ${odd} large` }));
  expect(main().dataset.view).toBe(`cam:${odd}`);
});

test("without WebGL the main camera is shown", async () => {
  vi.mocked(loadRenderer).mockResolvedValue(null);
  await open();
  expect(main().dataset.view).toBe("cam:front");
  expect(screen.getByText("The 3D view is not available in this browser.")).toBeTruthy();
});

test("how to turn the 3D view is told until somebody turns it", async () => {
  const first = await open();
  const told = () => screen.queryByText(/^Drag to turn/);
  expect(told()).toBeInTheDocument();
  const canvas = within(main()).getByRole("img", { name: /^3D view of the arm/ });
  fireEvent.pointerMove(canvas, { buttons: 0 });
  expect(told()).toBeInTheDocument();
  fireEvent.pointerMove(canvas, { buttons: 1 });
  expect(told()).toBeNull();
  first.unmount();
  await open();
  expect(told()).toBeNull();
});

test("the hint makes room for the running time", async () => {
  setPrefs({ turned: false });
  resetPanel({ state: "IDLE", cameras: front });
  await open();
  expect(await screen.findByText(/^Drag to turn/)).toBeTruthy();
  await act(async () => usePanel.setState({ status: status({ state: "POLICY", cameras: front }) }));
  expect(screen.queryByText(/^Drag to turn/)).toBeNull();
  await act(async () => usePanel.setState({ status: status({ state: "IDLE", cameras: front }) }));
  expect(screen.getByText(/^Drag to turn/)).toBeTruthy();
  await act(async () => usePanel.setState({ status: status({ state: "RECORDING", job: { dataset: "a", phase: "recording" }, cameras: front }) }));
  expect(screen.queryByText(/^Drag to turn/)).toBeNull();
});

test("only the arm itself is drawn, not a second one where the leader is", async () => {
  let tell: Parameters<typeof live.joints>[0] = () => {};
  vi.spyOn(live, "joints").mockImplementation((each) => { tell = each; return () => {}; });
  await open();
  act(() => tell({ follower: { a: 1 }, leader: { a: 90 }, objects: { cube: [1] } }));
  expect(renderer.setJoints.mock.lastCall![0]).toEqual({ follower: { a: 1 }, leader: {}, objects: { cube: [1] } });
});
