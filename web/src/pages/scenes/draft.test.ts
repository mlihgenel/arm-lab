import { readFileSync, writeFileSync } from "node:fs";
import { expect, test } from "vitest";
import { CONTAINERS, MOST_PARTS, OBJECTS, type ContainerShape, type ObjectShape, type SceneFile } from "./catalog";
import * as draft from "./draft";
import { sizeOf } from "./solids";

const examples = JSON.parse(readFileSync("../tests/fixtures/scene3d.json", "utf8")) as { scene: SceneFile }[];
const desk = () => structuredClone(examples.find(({ scene }) => scene.title === "Tidy desk")!.scene);
const mug = (scene: SceneFile) => scene.objects.find(({ id }) => id === "mug")!;
const block = (scene: SceneFile) => scene.objects.find(({ id }) => id === "block")!;
const tray = (scene: SceneFile) => scene.containers[0]!;

test("drag snaps to 5 mm and stays on the table", () => {
  expect(mug(draft.place(desk(), "mug", 0.2512, 0.0488)).start).toMatchObject({ x: 0.25, y: 0.05 });
  // The table ends at 0.6 and at ±0.45, and the mug is 7 cm wide.
  expect(mug(draft.place(desk(), "mug", 5, -5)).start).toMatchObject({ x: 0.56, y: -0.41 });
  const cup = draft.add(desk(), "cup")!; // 9.2 cm wide, and the agent counts the corners around it
  expect(draft.where(draft.place(cup.scene, cup.id, 5, 0), cup.id)![0]).toBe(0.55);
  expect(tray(draft.place(desk(), "tray", -5, 5)).at).toEqual([-0.24, 0.39]); // with its walls: 0.056
});

test("a turned container keeps its corners on the table", () => {
  const scene = desk();
  tray(scene).turn = 45;
  const [x] = tray(draft.place(scene, "tray", 5, 0)).at;
  expect(x + 0.056 * Math.SQRT2).toBeLessThanOrEqual(0.6);
  expect(x + 0.056 * Math.SQRT2).toBeGreaterThan(0.59);
});

test("an area moves as a whole and keeps its size", () => {
  const { x, y } = block(draft.place(desk(), "block", 0.3, 0)).start;
  expect(x).toEqual([0.235, 0.365]);
  expect(y).toEqual([-0.095, 0.095]);
  const [low, high] = block(draft.place(desk(), "block", 9, 0)).start.x as [number, number];
  expect(high - low).toBeCloseTo(0.13);
  expect(high).toBeLessThanOrEqual(0.6 - 0.015);
});

test("the far side of an area stays where it is when a corner is pulled, also past it", () => {
  const pulled = block(draft.stretch(desk(), "block", [1, 1], 0.3012, 0.1)).start;
  expect(pulled).toMatchObject({ x: [0.13, 0.3], y: [-0.13, 0.1] });
  const past = block(draft.stretch(desk(), "block", [1, 1], 0.05, 0.1)).start.x as [number, number];
  expect(past[0]).toBe(0.13);
  expect(past[1] - past[0]).toBeCloseTo(0.01);
});

test("an object starts at one place or in an area", () => {
  const one = draft.withArea(desk(), "block", false);
  expect(block(one).start).toMatchObject({ x: 0.195, y: -0.035 });
  const { x } = block(draft.withArea(one, "block", true)).start;
  expect(x).toEqual([0.145, 0.245]);
});

test("a turn goes round in steps of 15°, and any turn stays any turn", () => {
  let scene = desk();
  for (let i = 0; i < 13; i++) scene = draft.turn(scene, "mug", 15);
  expect(mug(scene).start.turn).toBe(-165);
  expect(block(draft.turn(desk(), "block", 15)).start.turn).toEqual([-180, 180]);
  expect(tray(draft.turn(desk(), "tray", -15)).turn).toBe(-15);
});

test("what is added has a free name and place, and the limit is kept", () => {
  let scene = desk();
  const before = scene.objects.length;
  const added = draft.add(scene, "box")!;
  expect(added.id).toBe("block-2");
  expect(added.scene.objects).toHaveLength(before + 1);
  scene = added.scene;
  const { x, y } = scene.objects.at(-1)!.start as { x: number; y: number };
  expect(draft.free(scene, x, y, 0.02, "block-2")).toBe(true);
  expect(draft.add(scene, "cup")!.scene.containers.at(-1)).toMatchObject({ id: "cup", inner: [0.08, 0.08], height: 0.1 });
  for (let i = 0; i < 40; i++) scene = draft.add(scene, "sphere")?.scene ?? scene;
  expect(scene.objects).toHaveLength(MOST_PARTS);
  expect(draft.add(scene, "box")).toBeNull();
});

test("the task follows what is removed or renamed, and its sentence with it", () => {
  const renamed = draft.rename(desk(), "block", "brick");
  expect(renamed.task).toEqual({ put: "brick", in: "tray", text: "Put the brick in the tray" });
  const gone = draft.remove(renamed, "brick")!;
  expect(gone.task).toMatchObject({ put: "mug", text: "Put the mug in the tray" });
  expect(draft.remove(gone, "mug")).toBeNull(); // something must be moved
  expect(draft.remove(desk(), "tray")).toBeNull(); // into something
  const own = { ...desk(), task: { put: "block", in: "tray", text: "Tidy up" } };
  expect(draft.rename(own, "block", "brick").task.text).toBe("Tidy up"); // the person's own words
});

test("a name that the agent would refuse is told why", () => {
  expect(draft.nameProblem(desk(), "block", "mug")).toBe("taken");
  for (const bad of ["", "Block", "a b", "-a", "a".repeat(41)]) expect(draft.nameProblem(desk(), "block", bad)).toBe("letters");
  expect(draft.nameProblem(desk(), "block", "block")).toBeNull();
});

test("a thing out of the reach of the arm is known", () => {
  expect(draft.farAway(desk(), "block")).toBe(false);
  expect(draft.farAway(draft.place(desk(), "block", 0.42, 0), "block")).toBe(true); // a part of its area
  expect(draft.farAway(draft.place(desk(), "tray", 0.5, 0.3), "tray")).toBe(true);
  expect(draft.farAway(draft.place(desk(), "tray", 0.05, 0.02), "tray")).toBe(true); // too near
});

test("a smaller table takes along what would hang over its edge", () => {
  const small = draft.withTable(desk(), { size: [0.5, 0.5] });
  expect(mug(small).start.x).toBe(0.3);
  expect((block(small).start.y as number[])[0]).toBeGreaterThanOrEqual(-0.25);
  expect(tray(small).at[1]).toBeLessThanOrEqual(0.25 - 0.056);
});

test("an area does not hang over the edge of a smaller table, though its middle does not", () => {
  const near = draft.place(desk(), "block", 0.195, -0.2);
  const [low] = block(draft.withTable(near, { size: [0.9, 0.5] })).start.y as [number, number];
  expect(low - Math.hypot(0.015, 0.015)).toBeGreaterThanOrEqual(-0.25);
});

test("a file name comes from the title", () => {
  expect(draft.fileName("Kalemi bardağa koy", [])).toBe("kalemi-bardaga-koy");
  expect(draft.fileName("Işık & Çöp", [])).toBe("isik-cop");
  expect(draft.fileName("Cube", ["cube", "cube-2"])).toBe("cube-3");
  expect(draft.fileName("机", [])).toBe("scene");
  expect(draft.fileName("CON", [])).toBe("scene-con");
  expect(draft.fileName(`${"a".repeat(39)} bcd`, ["a".repeat(39)])).toBe(`${"a".repeat(38)}-2`);
});

test("the new scenes are the ones that the agent has checked", () => {
  const made = Object.keys(OBJECTS).flatMap((put) => Object.keys(CONTAINERS).map((into) => draft.newScene(put as ObjectShape, into as ContainerShape, "studio", "oak")));
  const file = "../tests/fixtures/new_scenes.json"; // tests/test_scenecheck.py; UPDATE_FIXTURES=1 writes it
  if (process.env.UPDATE_FIXTURES) writeFileSync(file, `${JSON.stringify(made)}\n`);
  expect(JSON.parse(readFileSync(file, "utf8"))).toEqual(made);
});

test("nothing starts farther than the agent allows or off the table, whatever is typed or pulled", () => {
  const values = [-1.2, -0.95, 0, 0.15, 0.9, 1.05, 1.2];
  const sides = [0, 0.01, 0.5, 0.9, 1.8, 2];
  for (const table of [0.3, 0.9, 1.75, 2]) {
    const scene = draft.withTable(desk(), { size: [table, table] });
    const made = [
      ...sides.flatMap((side) => [draft.areaSize(scene, "block", side, side), draft.areaSize(scene, "mug", side, 0)]),
      ...values.flatMap((at) => [draft.typed(scene, "block", at, at), draft.place(scene, "block", at, at), draft.typed(scene, "tray", at, at),
        draft.stretch(scene, "block", [1, 1], at, at), draft.stretch(draft.typed(scene, "block", at, at), "block", [-1, -1], at, at),
        draft.withArea(draft.typed(draft.withArea(scene, "block", false), "block", at, at), "block", true),
        draft.stretch(draft.typed(draft.areaSize(scene, "block", 0, 0), "block", at, at), "block", [Math.sign(at) || 1, Math.sign(at) || 1], at, at)]),
    ];
    for (const { objects, containers } of made) {
      const spots = [...objects.flatMap(({ start }) => [[start.x].flat(), [start.y].flat()]), ...containers.flatMap(({ at }) => at.map((one) => [one]))];
      spots.forEach((ends, n) => {
        const middle = n % 2 ? 0 : 0.15;
        for (const end of ends) {
          expect(Math.abs(end)).toBeLessThanOrEqual(1);
          expect(Math.abs(end - middle)).toBeLessThanOrEqual(table / 2);
        }
        expect(ends.at(-1)!).toBeGreaterThanOrEqual(ends[0]!);
      });
    }
  }
});

test("an area that is wider than the table fills it", () => {
  const { x } = block(draft.areaSize(draft.withTable(desk(), { size: [2, 2] }), "block", 2, 0.1)).start;
  const [low, high] = x as [number, number];
  expect(low).toBeLessThan(-0.8);
  expect(high).toBeGreaterThan(0.95);
});

const bench = () => structuredClone(examples.find(({ scene }) => scene.title === "Workbench")!.scene);
const thing = (scene: SceneFile, id: string) => scene.objects.find((one) => one.id === id)!;

test("something made of parts is moved and turned like the rest, and stays on the table", () => {
  const scene = draft.place(bench(), "key", 5, 0);
  expect((thing(scene, "key").start.x as number)).toBeLessThan(0.6);
  expect(thing(draft.turn(bench(), "key", 15), "key").start.turn).toBe(55);
  expect(thing(scene, "key").parts).toEqual(thing(bench(), "key").parts);
});

test("something made of parts grows as a whole, within its limits", () => {
  const before = thing(bench(), "hammer");
  const long = Math.max(...sizeOf(before));
  const after = thing(draft.scaled(bench(), "hammer", 0.2), "hammer");
  expect(Math.max(...sizeOf(after))).toBeCloseTo(0.2, 4);
  after.parts!.forEach((part, n) => {
    part.size.forEach((side, axis) => expect(side).toBeCloseTo((before.parts![n]!.size[axis]! * 0.2) / long, 4));
    expect(part.turn).toEqual(before.parts![n]!.turn);
  });
  const wall = thing(draft.scaled(bench(), "key", 0.15), "key").parts![0]!;
  expect(wall.wall! / wall.size[0]).toBeCloseTo(0.2, 3);
  expect(draft.scaled(bench(), "key", 0.012)).toEqual(bench()); // its bit would be thinner than the agent takes
});

test("what was made larger is still something that the agent takes", () => {
  const made = (part: object, longest: number) => {
    const scene = bench();
    thing(scene, "hammer").parts = [{ shape: "box", size: [0.02, 0.02, 0.02], at: [0, 0, 0], turn: [0, 0, 0], ...part }];
    return thing(draft.scaled(scene, "hammer", longest), "hammer");
  };
  const far = made({ at: [0.2, 0, 0] }, 0.04).parts![0]!;
  expect(far.size).toEqual([0.04, 0.04, 0.04]);
  far.at.forEach((value) => expect(Math.abs(value)).toBeLessThanOrEqual(0.3));
  for (const angle of [10, 30, 45, 77]) {
    const longest = Math.max(...sizeOf(made({ turn: [0, 0, angle] }, 0.3)));
    expect(longest).toBeLessThanOrEqual(0.3);
    expect(longest).toBeGreaterThan(0.299);
  }
});

test("what stays in its place has one place, is not the task, and is never too far", () => {
  const scene = draft.withFixed(desk(), "mug", true);
  expect(mug(scene).fixed).toBe(true);
  expect(draft.farAway(draft.place(scene, "mug", 0.55, 0.3), "mug")).toBe(false);
  expect(draft.withFixed(scene, "mug", false)).toEqual(desk());
  expect(mug(draft.withArea(scene, "mug", true)).start).toEqual(mug(scene).start);
  expect(mug(draft.areaSize(scene, "mug", 0.1, 0.1)).start).toEqual(mug(scene).start);
  expect(draft.withFixed(desk(), "block", true)).toEqual(desk()); // the arm moves it
  const area = draft.withArea(desk(), "mug", true);
  mug(area).start.turn = [-180, 180];
  expect(mug(draft.withFixed(area, "mug", true)).start).toEqual({ x: 0.3, y: -0.12, turn: 0 });
});

test("the task never gets something that stays in its place", () => {
  const scene = draft.withFixed(desk(), "mug", true);
  expect(draft.remove(scene, "block")).toBeNull();
  const more = draft.add(scene, "cone")!;
  expect(draft.remove(more.scene, "block")!.task.put).toBe(more.id);
});
