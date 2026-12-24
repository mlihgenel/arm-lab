import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test, vi } from "vitest";
import { live } from "../api/live";
import { usePanel } from "../state/panel";
import { setPrefs } from "../state/prefs";
import { ack, front, resetPanel, screenWidth, status } from "../test/panel";
import { StageLayout } from "../shell/StageLayout";
import { loadRenderer } from "./loadRenderer";
import { CameraStrip } from "./CameraStrip";
import { Stage } from "./Stage";

vi.mock("./loadRenderer", () => ({ loadRenderer: vi.fn() }));
const renderer = { attach: vi.fn(), detach: vi.fn(), setSafeArea: vi.fn(), setView: vi.fn(), showLeader: vi.fn(), key: vi.fn(() => false), setJoints: vi.fn() };
const wrist = { wrist: { primary: false, age_ms: 10, problem: null, ready: true, preview_fps: null } };
let watch: ReturnType<typeof vi.spyOn>;
let shown: Set<string>;

beforeEach(() => {
  localStorage.clear();
  setPrefs({ views: {} });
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

test("the real arm starts with the 3D view, a simulation with the camera", async () => {
  const { unmount } = await open();
  expect(main().dataset.view).toBe("3d");
  unmount();
  resetPanel({ sim: true, cameras: front });
  await open();
  expect(main().dataset.view).toBe("cam:front");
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
