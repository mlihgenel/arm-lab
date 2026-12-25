import { expect, test } from "vitest";
import { toRadians } from "./mapping";

const jaw = { lower: -0.174533, upper: 1.74533 };
test("body joints are degrees", () => {
  expect(toRadians("deg", 90, jaw)).toBeCloseTo(Math.PI / 2);
  expect(toRadians("deg", -180, jaw)).toBeCloseTo(-Math.PI);
});
test("gripper 0..100 spans the joint limits", () => {
  expect(toRadians("percent", 0, jaw)).toBeCloseTo(jaw.lower);
  expect(toRadians("percent", 100, jaw)).toBeCloseTo(jaw.upper);
  expect(toRadians("percent", 130, jaw)).toBeCloseTo(jaw.upper);
  expect(toRadians("percent", 50, jaw)).toBeCloseTo((jaw.lower + jaw.upper) / 2);
});
test("a value that is missing turns nothing", () => {
  expect(toRadians("deg", undefined, jaw)).toBeNull();
  expect(toRadians("deg", NaN, jaw)).toBeNull();
});
