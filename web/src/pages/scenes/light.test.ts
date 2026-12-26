import { expect, test } from "vitest";
import { newScene } from "./draft";
import { aimAt, changeLamp, hang, lampsOf, pull, ownLight, shown, withLamp, withLevel, withoutLamp } from "./light";

const scene = newScene("box", "bin", "workshop", "oak");
const [first] = shown(scene.look, scene.light).sources;
const far = ({ from, to }: { from: number[]; to: number[] }) => Math.hypot(...from.map((value, axis) => value - to[axis]!));

test("the light of a look becomes lamps that hang where it came from", () => {
  const own = ownLight(scene);
  const [mine, fill] = own.light!.sources!;
  const way = (pos: number[], to: number[]) => { const by = pos.map((value, axis) => value - to[axis]!); return by.map((part) => part / Math.hypot(...by)); };
  way(mine!.from, mine!.to).forEach((part, axis) => expect(part).toBeCloseTo(way(first!.pos, first!.to)[axis]!, 2));
  expect(far(mine!)).toBeCloseTo(0.8, 2); // near enough to be taken
  expect([mine!.shadow, fill!.shadow, mine!.enabled, fill!.enabled]).toEqual([true, false, true, true]);
  expect(shown(own.look, own.light).ambient[0]).toBeCloseTo(shown(scene.look, undefined).ambient[0]!, 1);
  expect(ownLight(own)).toBe(own);
});
test("the lamps of a look can be used at once: the first change makes them those of the scene", () => {
  expect(lampsOf(scene)).toHaveLength(2);
  expect(scene.light).toBeUndefined();
  const off = changeLamp(scene, 1, { enabled: false });
  expect(lampsOf(off).map(({ enabled }) => enabled)).toEqual([true, false]);
  expect(shown(off.look, off.light).sources).toHaveLength(1);
  expect(withoutLamp(scene, 0).light!.sources).toHaveLength(1);
});
test("lamps are added up to the most, changed and removed", () => {
  let many = withLamp(scene)!;
  expect(many.light!.sources).toHaveLength(3); // beside those that were there
  many = withLamp(many)!;
  expect(withLamp(many)).toBeNull();
  const [third, fourth] = many.light!.sources!.slice(2);
  expect(far({ from: third!.from, to: fourth!.from })).toBeGreaterThan(0.1); // not in the same place
  expect(changeLamp(many, 3, { level: 0.2 }).light!.sources![3]!.level).toBe(0.2);
  expect(withoutLamp(many, 0).light!.sources).toHaveLength(3);
});
test("a lamp is hung and aimed within what the agent takes, and never on the point it shines at", () => {
  const at = (x: number, y: number, z: number) => hang(scene, 0, x, y, z).light!.sources![0]!;
  expect(at(0.1234, -0.2, 0.5).from).toEqual([0.123, -0.2, 0.5]);
  expect(at(0.1, -0.2, 0.5).to).toEqual(lampsOf(scene)[0]!.to); // it still shines there
  expect(at(9, -9, 9).from).toEqual([3, -3, 3]);
  expect(at(0.3, 0, -1).from[2]).toBeGreaterThanOrEqual(0.05);
  for (const lamp of [at(0.22, 0, 0.01), aimAt(hang(scene, 0, 0.3, 0.1, 0.05), 0, 0.3, 0.1).light!.sources![0]!]) expect(far(lamp)).toBeGreaterThanOrEqual(0.05);
  expect(aimAt(scene, 0, 5, -0.1).light!.sources![0]!.to).toEqual([1, -0.1, 0]);
  const high = changeLamp(scene, 0, { to: [0.2, 0, 0.2] });
  expect(aimAt(high, 0, 0.3, 0.1).light!.sources![0]!.to).toEqual([0.3, 0.1, 0.2]); // on the top of something
});
test("a hand does not throw a lamp far away, but leaves one there that was hung there", () => {
  const from = (one: typeof scene) => one.light!.sources![0]!.from;
  expect(from(pull(scene, 0, 9, -9, 9))).toEqual([1.5, -1.5, 2]);
  const away = hang(scene, 0, 2, 0, 2.5);
  expect(from(hang(away, 0, 2, 0.1, 2.5))).toEqual([2, 0.1, 2.5]);
  expect(from(pull(away, 0, 2, 0.1, 2.5))).toEqual([2, 0.1, 2.5]);
});
test("a level makes everything darker, the background too unless it was chosen", () => {
  const half = shown("studio", { level: 0.5 });
  expect(half.sources[0]!.color[0]).toBeCloseTo(shown("studio", undefined).sources[0]!.color[0]! / 2);
  expect(half.background[0]).not.toBe(shown("studio", undefined).background[0]);
  expect(shown("studio", { level: 0.5, background: ["#ffffff", "#ffffff"] }).background[0]).toBe("#ffffff");
  expect(withLevel(withLevel(scene, 0.5), 1).light).toBeUndefined();
});
