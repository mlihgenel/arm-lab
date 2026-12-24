import { Object3D, Vector3, type Camera, type Mesh, type Scene, type WebGLRenderer } from "three";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { RobotDescription } from "../../api/types.gen";
import type { Scene3d } from "../../state/scene3d";
import type { ArmModel } from "./arm";
import { StageRenderer } from "./renderer";

// Everything but the drawing is real: the fake WebGL only remembers the scene it was given.
let drawn: Scene | null = null;
let eye: Camera;
const gl = () => ({
  domElement: document.createElement("canvas"), shadowMap: {}, setPixelRatio: vi.fn(), setSize: vi.fn(),
  render: (scene: Scene, camera: Camera) => { drawn = scene; eye = camera; },
}) as unknown as WebGLRenderer;
const cube: Scene3d = {
  scene: "cube", statics: [],
  bodies: [{ id: "cube", geoms: [{ shape: "box", size: [0.03, 0.03, 0.03], pos: [0, 0, 0], quat: [1, 0, 0, 0], color: "#dd2222" }] }],
};
const there = { follower: {}, leader: {}, objects: { cube: [0.2, 0.1, 0.015, 1, 0, 0, 0] } };
const seen = () => drawn!.getObjectByName("cube") as Mesh | undefined;

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["requestAnimationFrame", "cancelAnimationFrame", "performance"] });
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} });
});
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); drawn = null; });

function stage() {
  const renderer = new StageRenderer(gl(), { joints: [] } as unknown as RobotDescription, { model: "", root: "base", joints: [] } as ArmModel, new Object3D(), "high");
  const host = document.createElement("div");
  Object.defineProperties(host, { clientWidth: { value: 800 }, clientHeight: { value: 600 } });
  renderer.attach(host);
  renderer.setLive(true);
  return renderer;
}
const settle = () => vi.advanceTimersByTime(200);

test("an object that lies still is shown although the scene comes after its place", () => {
  const renderer = stage();
  renderer.setJoints(there); // said once: the agent sends only what changed
  renderer.setTable(cube);
  settle();
  expect(seen()!.visible).toBe(true);
  expect(seen()!.position.toArray()).toEqual([0.2, 0.1, 0.015]);
});

test("without a connection no object is shown, and it is back with the connection", () => {
  const renderer = stage();
  renderer.setTable(cube);
  renderer.setJoints(there);
  renderer.setLive(false);
  settle();
  expect(seen()!.visible).toBe(false);
  renderer.setJoints(there); // late, from before
  settle();
  expect(seen()!.visible).toBe(false);
  renderer.setLive(true);
  settle();
  expect(seen()!.visible).toBe(true);
});

test("the table goes with its scene", () => {
  const renderer = stage();
  renderer.setTable(cube);
  renderer.setJoints(there);
  renderer.setTable(null);
  settle();
  expect(seen()).toBeUndefined();
});

/** From where, and in which direction. */
const look = () => ({ from: eye.position.clone(), to: eye.getWorldDirection(new Vector3()) });
const near = (a: Vector3, b: Vector3) => expect(a.distanceTo(b)).toBeLessThan(1e-6);

test("Shift and an arrow slide the view without turning it, and a view button brings it back", () => {
  const renderer = stage();
  settle();
  const start = look();
  expect(renderer.key("ArrowRight", true)).toBe(true);
  settle();
  const slid = look();
  expect(slid.from.distanceTo(start.from)).toBeGreaterThan(0.02);
  near(slid.to, start.to);
  // Turning goes around the place it was moved to: the distance to it stays.
  renderer.key("ArrowLeft");
  renderer.key("ArrowRight");
  settle();
  near(look().from, slid.from);
  renderer.setView("home");
  settle();
  near(look().from, start.from);
  near(look().to, start.to);
});

test("the view cannot slide away from the arm, nor below the table", () => {
  const renderer = stage();
  for (let i = 0; i < 200; i++) renderer.key("ArrowRight", true);
  settle();
  expect(look().from.length()).toBeLessThan(2);
  renderer.setView("front");
  for (let i = 0; i < 200; i++) renderer.key("ArrowDown", true);
  settle();
  expect(look().from.y).toBeGreaterThan(0);
});
