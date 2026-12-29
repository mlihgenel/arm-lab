import { Object3D, Vector3, type Camera, type Mesh, type PerspectiveCamera, type Scene, type WebGLRenderer } from "three";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { RobotDescription } from "../../api/types.gen";
import type { Scene3d, SceneCamera } from "../../state/scene3d";
import type { ArmModel } from "./arm";
import { Look } from "./look";
import { StageRenderer } from "./renderer";

// Everything but the drawing is real: the fake WebGL only remembers the scene it was given.
let drawn: Scene | null = null;
let eye: Camera;
const gl = () => ({
  domElement: document.createElement("canvas"), shadowMap: {}, setPixelRatio: vi.fn(), setSize: vi.fn(),
  render: (scene: Scene, camera: Camera) => { drawn = scene; eye = camera; },
}) as unknown as WebGLRenderer;
const cube: Scene3d = {
  scene: "cube", statics: [], cameras: {},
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

const above: SceneCamera = { on: null, pos: [0.2, 0, 0.7], right: [0, -1, 0], up: [1, 0, 0], fovy: 48, aspect: null };
const held: SceneCamera = { on: "gripper", pos: [0, 0.055, -0.045], right: [1, 0, 0], up: [0, 1, 0], fovy: 48, aspect: 16 / 9 };

/** Every picture that was drawn: through which camera, and what was hidden then. */
function filming() {
  let renderer: StageRenderer | undefined = undefined as StageRenderer | undefined;
  const made: { eye: PerspectiveCamera; ghost: boolean; marks: boolean; shadows: boolean }[] = [];
  const fake = gl() as unknown as Record<string, unknown> & { shadowMap: { autoUpdate: boolean } };
  const arm = { model: "", root: "base", joints: [
    { name: "wrist_roll", type: "revolute", parent: "base", child: "hand", xyz: [0, 0, 0.3], rpy: [0, 0, 0], axis: [0, 0, 1], lower: -3, upper: 3 },
    { name: "gripper", type: "revolute", parent: "hand", child: "jaw", xyz: [0, 0, 0], rpy: [0, 0, 0], axis: [0, 0, 1], lower: -1, upper: 1 },
    { name: "tip", type: "fixed", parent: "hand", child: "point", xyz: [0, 0, 0], rpy: [0, 0, 0] },
  ] } as unknown as ArmModel;
  const robot = { joints: [{ name: "wrist_roll", unit: "degrees" }, { name: "gripper", unit: "percent", group: "gripper" }] } as unknown as RobotDescription;
  const parts = new Object3D();
  const base = new Object3D(); base.name = "base"; parts.add(base);
  const built = renderer = new StageRenderer(Object.assign(fake, {
    setViewport: vi.fn(),
    render: (scene: Scene, through: PerspectiveCamera) => {
      scene.updateMatrixWorld();
      const ghosts = renderer ? (renderer as unknown as { leader: { root: Object3D } }).leader.root.visible : false;
      made.push({ eye: through, ghost: ghosts, marks: ((renderer as unknown as { table?: { marks: Object3D } })?.table?.marks.visible) ?? false, shadows: fake.shadowMap.autoUpdate });
    },
  }) as unknown as WebGLRenderer, robot, arm, parts, "high");
  fake.shadowMap.autoUpdate = true;
  const box = (width: number, height: number) => Object.defineProperties(document.createElement("canvas"), { clientWidth: { value: width }, clientHeight: { value: height } });
  return { renderer: built, made, fake, box };
}
const direction = (camera: Camera) => camera.getWorldDirection(new Vector3());

test("a camera of the scene is drawn from its place, without the leader and the marks", () => {
  const { renderer, made, box } = filming();
  const host = document.createElement("div");
  Object.defineProperties(host, { clientWidth: { value: 200 }, clientHeight: { value: 150 } });
  renderer.attach(host);
  renderer.setLive(true);
  renderer.setTable(cube);
  renderer.setJoints({ ...there, leader: { wrist_roll: 40 } });
  const canvas = box(1000, 600);
  const stop = renderer.film(canvas, above, [640, 480]);
  made.length = 0;
  renderer.setJoints({ ...there, follower: { wrist_roll: 10 }, leader: { wrist_roll: 30 } });
  settle();
  const [camera, own] = made;
  expect(made).toHaveLength(2);
  near(camera!.eye.getWorldPosition(new Vector3()), new Vector3(0.2, 0.7, 0)); // z is up in the scene, y in the view
  near(direction(camera!.eye), new Vector3(0, -1, 0));
  expect(camera).toMatchObject({ ghost: false, marks: false, shadows: true });
  expect(own).toMatchObject({ ghost: true, marks: true, shadows: false }); // the shadows are the same
  expect([canvas.width, canvas.height]).toEqual([800, 600]); // the shape of what is recorded
  stop();
  expect(camera!.eye.parent).toBeNull();
  made.length = 0;
  renderer.setJoints({ ...there, follower: { wrist_roll: 20 } });
  settle();
  expect(made).toHaveLength(1);
});

test("the camera on the gripper goes with it", () => {
  const { renderer, made, box } = filming();
  renderer.setLive(true);
  renderer.film(box(400, 300), held, [640, 480]);
  settle();
  const { eye } = made.at(-1)!;
  near(eye.getWorldPosition(new Vector3()), new Vector3(0, 0.255, -0.055));
  expect(eye.aspect).toBeCloseTo(16 / 9);
  renderer.setJoints({ follower: { wrist_roll: 90 }, leader: {} });
  settle();
  near(eye.getWorldPosition(new Vector3()), new Vector3(-0.055, 0.255, 0));
});

test("cameras are drawn sharp when the 3D view itself is small or not on the page", () => {
  const { renderer, fake, box } = filming();
  const setRatio = fake.setPixelRatio as ReturnType<typeof vi.fn>;
  const setSize = fake.setSize as ReturnType<typeof vi.fn>;
  renderer.film(box(1000, 750), above, [640, 480]);
  expect(setSize.mock.lastCall!.slice(0, 2)).toEqual([1000, 750]);
  const host = document.createElement("div");
  Object.defineProperties(host, { clientWidth: { value: 200 }, clientHeight: { value: 150 } });
  renderer.attach(host);
  expect(setSize.mock.lastCall!.slice(0, 2)).toEqual([200, 150]);
  expect(setRatio.mock.lastCall![0] * 200).toBeGreaterThanOrEqual(1000);
  renderer.film(box(3000, 300), above, [1000, 100]);
  expect(setRatio.mock.lastCall![0] * 200).toBeGreaterThanOrEqual(3000);
  expect(fake.setViewport).toHaveBeenLastCalledWith(0, 0, 200, 150); // the 3D view fills the canvas again
});

test("a picture of a scene does not disturb the cameras that are shown", async () => {
  const { renderer, fake, box } = filming();
  (fake.domElement as HTMLCanvasElement).toDataURL = () => "data:image/jpeg;base64,AA";
  renderer.film(box(400, 300), above, [640, 480]);
  expect(await renderer.picture(cube, {})).toBeNull();
});

test("a picture that fails leaves the shadows, the leader and the marks as they were", () => {
  const { renderer, fake, box } = filming();
  const canvas = box(400, 300);
  canvas.getContext = () => { throw new Error("lost"); };
  renderer.setLive(true);
  expect(() => renderer.film(canvas, above, [640, 480])).toThrow("lost");
  expect(fake.shadowMap.autoUpdate).toBe(true);
});

/** An arm of six joints in a row; the first one says where it stands. */
function armed() {
  const names = [1, 2, 3, 4, 5, 6].map((n) => `j${n}`);
  const parts = new Object3D();
  for (const name of ["base", ...names]) { const link = new Object3D(); link.name = name; parts.add(link); }
  const joints = names.map((name, i) => ({ name, type: "revolute", parent: i ? names[i - 1]! : "base", child: name, xyz: [0, 0, 0], rpy: [0, 0, 0], axis: [0, 0, 1], lower: -2, upper: 2 }));
  const renderer = new StageRenderer(gl(), { joints: names.map((name) => ({ name, unit: "deg", group: "arm" })) } as unknown as RobotDescription, { model: "", root: "base", joints } as ArmModel, parts, "high");
  const host = document.createElement("div");
  Object.defineProperties(host, { clientWidth: { value: 800 }, clientHeight: { value: 600 } });
  renderer.attach(host);
  const degrees = () => { settle(); return Math.round((drawn!.getObjectByName("j1")!.rotation.z * 180) / Math.PI) || 0; }; // no -0
  const at = (value: number) => ({ follower: Object.fromEntries(names.map((name) => [name, value])), leader: {}, objects: {} });
  return { renderer, degrees, at };
}

test("on Home the arm that is not connected greets, and elsewhere it does not", () => {
  const { renderer, degrees } = armed();
  expect(degrees()).toBe(0);
  renderer.welcome(true);
  renderer.setPlay(true, false);
  expect(degrees()).toBe(-20);
  renderer.welcome(false);
  expect(degrees()).toBe(0);
});

test("on Home the connected arm stands as the real one does", () => {
  const { renderer, degrees, at } = armed();
  renderer.welcome(true);
  renderer.setPlay(true, true);
  renderer.play("wave");
  renderer.setJoints(at(33)); // before the panel knows that the arm is connected
  expect(degrees()).not.toBe(33);
  renderer.setPlay(false, true);
  renderer.play("dance"); // a press that came too late
  expect(degrees()).toBe(33);
  renderer.setJoints(at(41));
  expect(degrees()).toBe(41);
  renderer.welcome(false);
  expect(degrees()).toBe(41);
});

test("Home has its own view: the one that a person chose is back after it", () => {
  const { renderer } = armed();
  renderer.key("ArrowRight", true);
  settle();
  const chosen = look();
  renderer.welcome(true);
  settle();
  expect(look().from.distanceTo(chosen.from)).toBeGreaterThan(0.05);
  renderer.welcome(false);
  settle();
  near(look().from, chosen.from);
  near(look().to, chosen.to);
});

test("on Home the drawing goes on while the arm moves, and rests with it", () => {
  const { renderer } = armed();
  renderer.welcome(true);
  const pictures = (ms: number) => { let count = 0; const before = drawn; for (let t = 0; t < ms; t += 40) { drawn = null; vi.advanceTimersByTime(40); if (drawn) count++; } drawn ??= before; return count; };
  renderer.setPlay(true, true);
  pictures(200);
  expect(pictures(1000)).toBeGreaterThan(15);
  renderer.setPlay(true, false);
  pictures(200);
  expect(pictures(1000)).toBe(0);
  renderer.play("bow");
  expect(pictures(1000)).toBeGreaterThan(15);
  renderer.welcome(false); // on the other pages nothing plays
  pictures(200);
  expect(pictures(1000)).toBe(0);
});

test("an arm that nobody has read yet is drawn straight, not as it played or as another arm stood", () => {
  const { renderer, degrees, at } = armed();
  renderer.welcome(true);
  renderer.setPlay(true, true);
  expect(degrees()).not.toBe(0);
  renderer.setPlay(false, true); // connected, and no values yet
  expect(degrees()).toBe(0);
  renderer.setJoints(at(41));
  renderer.setJoints({ follower: {}, leader: {} });
  expect(degrees()).toBe(0);
});

test("coming back to Home with a connected arm never shows the greeting, not even in the first picture", () => {
  const { renderer, degrees, at } = armed();
  renderer.welcome(true);
  renderer.setPlay(true, true);
  renderer.welcome(false);
  renderer.setJoints(at(41));
  renderer.welcome(true); // drawn at once, before the page says whether an arm is connected
  expect(degrees()).toBe(41);
});

test("without a graphics card the light from around, which takes seconds, is only made when a person wants the high quality", () => {
  const lit: string[] = [];
  const studio = vi.spyOn(Look.prototype as unknown as { studio(theme: string): null }, "studio").mockImplementation((theme) => { lit.push(theme); return null; });
  const card = (software: boolean, graphics: "auto" | "high") =>
    new StageRenderer(gl(), { joints: [] } as unknown as RobotDescription, { model: "", root: "base", joints: [] } as ArmModel, new Object3D(), graphics, software);
  const slow = card(true, "auto");
  slow.setLook("dark");
  expect(lit).toEqual([]);
  slow.setGraphics("high");
  expect(lit).toEqual(["dark"]);
  card(false, "auto").setLook("light");
  expect(lit).toEqual(["dark", "light"]);
  studio.mockRestore();
});

test("the places of a test stay when another version of the table is set", () => {
  const { renderer } = filming();
  const seen = () => (renderer as unknown as { table: { marks: Object3D } }).table.marks.getObjectByName("missed");
  renderer.setTries([{ at: [0.2, 0], worked: false }]); // the table is not there yet
  renderer.setTable({ scene: "cube", statics: [], bodies: [] });
  expect(seen()).toBeTruthy();
  renderer.setTable({ scene: "cube", statics: [], bodies: [] });
  expect(seen()).toBeTruthy();
  renderer.setTries([]);
  expect(seen()).toBeUndefined();
});
