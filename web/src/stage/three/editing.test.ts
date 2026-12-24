import { Object3D, Vector3, type Camera, type Scene, type WebGLRenderer } from "three";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { RobotDescription } from "../../api/types.gen";
import type { ArmModel } from "./arm";
import type { Draft3d, Hands } from "./editing";
import { StageRenderer } from "./renderer";

let scene: Scene;
let eye: Camera;
let canvas: HTMLCanvasElement;
let hands: { [K in keyof Hands]: ReturnType<typeof vi.fn<Hands[K]>> };
let renderer: StageRenderer;
const box = { shape: "box" as const, size: [0.03, 0.03, 0.03] as [number, number, number], pos: [0, 0, 0] as [number, number, number], quat: [1, 0, 0, 0] as [number, number, number, number], color: "#dd2222" };
const top = { ...box, size: [0.9, 0.9, 0.04] as [number, number, number], pos: [0.15, 0, -0.02] as [number, number, number] };
const draft: Draft3d = {
  drawn: { scene: "draft", statics: [{ id: "table", pos: [0, 0, 0], quat: [1, 0, 0, 0], geoms: [top] }], bodies: [{ id: "item-a", geoms: [box] }, { id: "item-b", geoms: [box] }] },
  places: { "item-a": [0.2, 0.1, 0.015, 1, 0, 0, 0], "item-b": [0.3, -0.1, 0.015, 1, 0, 0, 0] },
  selected: null, far: false, area: null, reach: { x: 0.04, near: 0.1, far: 0.39 },
};
const settle = () => vi.advanceTimersByTime(200);

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["requestAnimationFrame", "cancelAnimationFrame", "performance"] });
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} });
  canvas = document.createElement("canvas");
  canvas.setPointerCapture = canvas.releasePointerCapture = vi.fn();
  Object.defineProperty(canvas, "clientHeight", { value: 600 });
  canvas.getBoundingClientRect = () => new DOMRect(0, 0, 800, 600);
  const gl = { domElement: canvas, shadowMap: {}, setPixelRatio() {}, setSize() {}, render: (drawn: Scene, camera: Camera) => { scene = drawn; eye = camera; } } as unknown as WebGLRenderer;
  renderer = new StageRenderer(gl, { joints: [] } as unknown as RobotDescription, { model: "", root: "base", joints: [] } as ArmModel, new Object3D(), "high");
  const host = document.createElement("div");
  Object.defineProperties(host, { clientWidth: { value: 800 }, clientHeight: { value: 600 } });
  document.body.replaceChildren(host);
  renderer.attach(host);
  hands = { pick: vi.fn(), drag: vi.fn(), stretch: vi.fn(), drop: vi.fn() };
  renderer.edit(hands);
  renderer.showDraft(draft);
  settle();
});
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); });

/** Press, move or let go over a point of the table (metres in the frame of the arm). */
function pointer(type: string, x: number, y: number, z = 0, more: PointerEventInit = {}) {
  const at = new Vector3(x, z, -y).project(eye);
  canvas.dispatchEvent(new PointerEvent(type, { clientX: (at.x + 1) * 400, clientY: (1 - at.y) * 300, pointerId: 1, bubbles: true, cancelable: true, ...more }));
}

test("a thing is picked and pulled without a jump, and the view stays", () => {
  const before = eye.position.clone();
  pointer("pointerdown", 0.2, 0.1, 0.015);
  expect(hands.pick).toHaveBeenCalledWith("item-a");
  expect(hands.drag).not.toHaveBeenCalled(); // only pressed
  pointer("pointermove", 0.3, 0.15, 0.015);
  const [id, x, y] = hands.drag.mock.lastCall!;
  expect(id).toBe("item-a");
  expect(x).toBeCloseTo(0.3, 1);
  expect(y).toBeCloseTo(0.15, 1);
  pointer("pointerup", 0.3, 0.15);
  expect(hands.drop).toHaveBeenCalledOnce();
  settle();
  expect(eye.position.distanceTo(before)).toBe(0);
  hands.drag.mockClear();
  pointer("pointermove", 0.2, 0.1);
  expect(hands.drag).not.toHaveBeenCalled(); // let go
});

test("the empty table turns the view, and a click on it picks nothing", () => {
  const before = eye.position.clone();
  pointer("pointerdown", 0.1, 0.25);
  pointer("pointerup", 0.1, 0.25);
  expect(hands.pick).toHaveBeenLastCalledWith(null);
  hands.pick.mockClear();
  pointer("pointerdown", 0.1, 0.25);
  pointer("pointermove", 0.1, 0.35);
  pointer("pointerup", 0.1, 0.35);
  settle();
  expect(hands.pick).not.toHaveBeenCalled();
  expect(eye.position.distanceTo(before)).toBeGreaterThan(0.01);
});

test("the arrow keys push away from the person, wherever they look from", () => {
  renderer.setView("behind");
  settle();
  expect(renderer.push("ArrowUp")).toEqual([1, 0]); // the arm looks along x
  expect(renderer.push("ArrowRight")).toEqual([0, -1]);
  renderer.setView("front");
  settle();
  expect(renderer.push("ArrowUp")).toEqual([-1, 0]);
  expect(renderer.push("ArrowRight")).toEqual([0, 1]);
  renderer.setView("top");
  settle();
  expect(renderer.push("ArrowUp")).toEqual([1, 0]);
  expect(renderer.push("r")).toBeNull();
});

test("a corner of the start area is pulled", () => {
  renderer.showDraft({ ...draft, selected: "item-a", area: { x: [0.15, 0.25], y: [0.05, 0.15] } });
  settle();
  pointer("pointerdown", 0.25, 0.15);
  pointer("pointermove", 0.3, 0.2);
  const [corner, x, y] = hands.stretch.mock.lastCall!;
  expect(corner).toEqual([1, 1]);
  expect(x).toBeCloseTo(0.3);
  expect(y).toBeCloseTo(0.2);
  expect(hands.pick).not.toHaveBeenCalled();
});

test("a second finger does not disturb the first", () => {
  pointer("pointerdown", 0.2, 0.1, 0.015);
  pointer("pointerdown", 0.3, -0.1, 0.015, { pointerId: 2 });
  expect(hands.pick).toHaveBeenCalledOnce();
  pointer("pointermove", 0.4, 0, 0, { pointerId: 2 });
  pointer("pointerup", 0.4, 0, 0, { pointerId: 2 });
  expect(hands.drag).not.toHaveBeenCalled();
  expect(hands.drop).not.toHaveBeenCalled();
});

test("moving something keeps everything that looks the same", () => {
  const [table, a] = ["table", "item-a"].map((id) => scene.getObjectByName(id)!);
  renderer.showDraft({ ...draft, places: { ...draft.places, "item-a": [0.25, 0.1, 0.015, 1, 0, 0, 0] } });
  settle();
  expect(scene.getObjectByName("item-a")).toBe(a);
  expect(a!.position.x).toBe(0.25);
  const wide = { ...box, size: [0.06, 0.03, 0.03] as [number, number, number] };
  renderer.showDraft({ ...draft, drawn: { ...draft.drawn, bodies: [{ id: "item-a", geoms: [wide] }] } });
  settle();
  expect(scene.getObjectByName("item-a")).not.toBe(a);
  expect(scene.getObjectByName("item-a")!.visible).toBe(true);
  expect(scene.getObjectByName("item-a")!.position.x).toBe(0.2);
  expect(scene.getObjectByName("item-b")).toBeUndefined();
  expect(scene.getObjectByName("table")).toBe(table);
});

test("from above one looks through the arm, but only in the editor", () => {
  const print = () => (renderer as unknown as { look: { print: { opacity: number } } }).look.print.opacity;
  expect(print()).toBe(1);
  renderer.setView("top");
  expect(print()).toBeLessThan(0.5);
  renderer.setView("home");
  expect(print()).toBe(1);
  renderer.setView("top");
  renderer.edit(null);
  expect(print()).toBe(1);
});

test("after the editor nothing of it is left", () => {
  const count = () => { let n = 0; scene.traverse(() => n++); return n; };
  renderer.edit(null);
  settle();
  const clean = count();
  renderer.edit(hands);
  renderer.showDraft({ ...draft, selected: "item-a", far: true, area: { x: [0.1, 0.2], y: [0, 0.1] } });
  settle();
  expect(count()).toBeGreaterThan(clean);
  renderer.edit(null);
  settle();
  expect(count()).toBe(clean);
  pointer("pointerdown", 0.2, 0.1, 0.015);
  expect(hands.pick).not.toHaveBeenCalled();
});
