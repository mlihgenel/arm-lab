import { act, render } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { live } from "../api/live";
import { useLiveRenderer } from "../stage/useLiveRenderer";
import { loadRenderer } from "../stage/loadRenderer";
import { front, json, resetPanel, status } from "../test/panel";
import { usePanel } from "./panel";
import { forgetScenes } from "./scene3d";

vi.mock("../stage/loadRenderer", () => ({ loadRenderer: vi.fn() }));
const renderer = { attach: vi.fn(), detach: vi.fn(), setSafeArea: vi.fn(), setView: vi.fn(), setLive: vi.fn(), key: vi.fn(() => false), setJoints: vi.fn(), setTable: vi.fn(), turnGripper: vi.fn(), film: vi.fn(), setTries: vi.fn() };
const described = { scene: "cube", statics: [], bodies: [], cameras: {} };

function Probe() {
  useLiveRenderer();
  return null;
}

const mockScenes = (answer: () => Response = () => json(described)) => {
  const fetch = vi.fn<(path: string) => Promise<Response>>(async () => answer());
  vi.stubGlobal("fetch", (path: string) => (path.startsWith("/api/scene3d/") ? fetch(path) : Promise.resolve(json({ rounds: [] }))));
  return fetch;
};

afterEach(() => { vi.useRealTimers(); });
beforeEach(() => {
  forgetScenes();
  resetPanel({ cameras: front });
  renderer.setTable.mockClear();
  vi.mocked(loadRenderer).mockResolvedValue(renderer as never);
  vi.spyOn(live, "joints").mockReturnValue(() => {});
});

test("late 409 after unmount does not write conflicts for an inactive key", async () => {
  vi.useFakeTimers();
  let rejectLate409: (r: Response) => void = () => {};
  const fetchLate = mockScenes();
  fetchLate.mockImplementationOnce(() => new Promise((done) => { rejectLate409 = done; }));
  resetPanel({ sim: true, sim_scene: "desk", sim_scene_revision: "r1", cameras: front });
  const v1 = render(<Probe />);
  await act(() => vi.advanceTimersByTimeAsync(10));
  expect(fetchLate).toHaveBeenCalledTimes(1);
  v1.unmount();

  // In-flight 409 resolves AFTER unmount -> must not consume retries on a later mount
  await act(async () => {
    rejectLate409(new Response(JSON.stringify({ error: "changed" }), { status: 409 }));
    await vi.advanceTimersByTimeAsync(10);
  });
  fetchLate.mockClear();
  fetchLate.mockImplementation(async () => new Response(JSON.stringify({ error: "changed" }), { status: 409 }));
  const v2 = render(<Probe />);
  await act(() => vi.advanceTimersByTimeAsync(20_000));
  expect(fetchLate).toHaveBeenCalledTimes(3);
  v2.unmount();
});

test("useLiveRenderer keeps the old table only while switching, and clears it on terminal 404/422/409 or failed switch", async () => {
  vi.useFakeTimers();
  for (const code of [404, 422, 409] as const) {
    forgetScenes();
    renderer.setTable.mockClear();
    const fetchErr = mockScenes(() => json({ ...described, scene: "cube" }));
    resetPanel({ sim: true, sim_scene: "cube", sim_scene_revision: "orig", cameras: front });
    const view = render(<Probe />);
    await act(() => vi.advanceTimersByTimeAsync(10));
    expect(renderer.setTable).toHaveBeenLastCalledWith({ ...described, scene: "cube" });

    // Switch starts -> old table kept while connecting
    fetchErr.mockImplementation(async () => new Response(JSON.stringify({ error: "bad" }), { status: code }));
    renderer.setTable.mockClear();
    await act(async () => {
      usePanel.setState({
        status: status({
          sim: true,
          sim_scene: "cube",
          sim_scene_revision: `bad-${code}`,
          sim_scene_trying: true,
          sim_scene_undo: "u1",
          switch: { id: `sw-${code}`, to: "sim", step: "connecting", scene: "cube", temporary: true, message: null },
          cameras: front,
        }),
      });
      await vi.advanceTimersByTimeAsync(10);
    });
    expect(renderer.setTable, `kept while switching (${code})`).not.toHaveBeenCalledWith(null);

    // Switch finishes -> once terminal failure occurs, old table MUST be cleared to null
    await act(async () => {
      usePanel.setState({
        status: status({
          sim: true,
          sim_scene: "cube",
          sim_scene_revision: `bad-${code}`,
          sim_scene_trying: true,
          sim_scene_undo: "u1",
          switch: { id: `sw-${code}`, to: "sim", step: "done", scene: "cube", temporary: true, message: null },
          cameras: front,
        }),
      });
      await vi.advanceTimersByTimeAsync(20_000);
    });
    expect(renderer.setTable, `cleared after terminal ${code}`).toHaveBeenLastCalledWith(null);
    view.unmount();
  }
});
