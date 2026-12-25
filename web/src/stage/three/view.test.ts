import { expect, test } from "vitest";
import { framing } from "./view";

test("the arm is centred in the part that nothing covers", () => {
  expect(framing(1000, 800, { left: 0, top: 0, right: 0, bottom: 0 })).toEqual({ x: 0, y: 0, zoom: 1 });
  const { x, y, zoom } = framing(1000, 800, { left: 0, top: 64, right: 300, bottom: 164 });
  expect(x).toBe(150);
  expect(y).toBe(50);
  expect(zoom).toBeLessThan(1);
  expect(zoom).toBeGreaterThan(0.5);
});
test("a stage that is almost covered still gives a usable view", () => {
  expect(framing(300, 200, { left: 0, top: 100, right: 290, bottom: 150 }).zoom).toBeGreaterThanOrEqual(0.4);
  expect(framing(0, 0, { left: 0, top: 0, right: 0, bottom: 0 }).zoom).toBe(1);
});
