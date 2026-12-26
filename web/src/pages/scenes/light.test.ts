import { expect, test } from "vitest";
import { newScene } from "./draft";
import { aim, aimed, changeLamp, ownLight, shown, withLamp, withoutLamp } from "./light";

const scene = newScene("box", "bin", "workshop", "oak");
const [first] = shown(scene.look, scene.light).sources;

test("where a light comes from is a direction, a height and a distance, and back again", () => {
  const lamp = { kind: "lamp" as const, from: [0.22, 1, 1] as [number, number, number], to: [0.22, 0, 0] as [number, number, number], level: 1, color: "#ffffff", width: 60, shadow: true };
  const at = aim(lamp);
  expect(at.direction).toBeCloseTo(90); // the left of the arm
  expect(at.height).toBeCloseTo(45);
  expect(at.far).toBeCloseTo(Math.SQRT2);
  aimed(lamp, at).from.forEach((value, n) => expect(value).toBeCloseTo(lamp.from[n]!, 3));
  expect(aimed(lamp, { ...at, direction: -90 }).from[1]).toBeCloseTo(-1);
});
test("a light stays within what the agent takes", () => {
  const { from } = aimed({ kind: "daylight", from: [1, 0, 1], to: [0.22, 0, 0], level: 1, color: "#ffffff", shadow: true }, { direction: 0, height: 0, far: 9 });
  expect(from[0]).toBeLessThanOrEqual(3);
  expect(from[2]).toBeGreaterThanOrEqual(0.05);
});
test("a light of its own begins as the look that is chosen", () => {
  const own = ownLight(scene);
  const [mine] = shown(own.look, own.light).sources;
  mine!.color.forEach((value, n) => expect(value).toBeCloseTo(first!.color[n]!, 1));
  expect(mine!.pos[0]).toBeCloseTo(first!.pos[0], 2);
  expect(shown(own.look, own.light).ambient[0]).toBeCloseTo(shown(scene.look, undefined).ambient[0]!, 1);
});
test("a light does not come nearer than the agent takes when it is turned", () => {
  const near = { kind: "lamp" as const, from: [0.05, 0, 0.5] as [number, number, number], to: [0, 0, 0.5] as [number, number, number], level: 1, color: "#ffffff", width: 60, shadow: true };
  for (let height = 0; height <= 90; height += 5) {
    const { from, to } = aimed(near, { ...aim(near), height, direction: height * 3 });
    expect(Math.hypot(...from.map((value, axis) => value - to[axis]!))).toBeGreaterThanOrEqual(0.05);
  }
});
test("lights are added up to the most, changed and removed", () => {
  let many = ownLight(scene);
  for (let n = 0; n < 9; n++) many = withLamp(many, "lamp") ?? many;
  expect(many.light!.sources).toHaveLength(4);
  expect(withLamp(many, "lamp")).toBeNull();
  expect(changeLamp(many, 3, { level: 0.2 }).light!.sources![3]!.level).toBe(0.2);
  expect(changeLamp(many, 3, { kind: "daylight" }).light!.sources![3]!.width).toBeUndefined();
  expect(withoutLamp(many, 0).light!.sources).toHaveLength(3);
});
test("a level makes everything darker, the sky too unless it was chosen", () => {
  const half = shown("studio", { level: 0.5 });
  expect(half.sources[0]!.color[0]).toBeCloseTo(shown("studio", undefined).sources[0]!.color[0]! / 2);
  expect(half.sky[0]).not.toBe(shown("studio", undefined).sky[0]);
  expect(shown("studio", { level: 0.5, sky: ["#ffffff", "#ffffff"] }).sky[0]).toBe("#ffffff");
});
