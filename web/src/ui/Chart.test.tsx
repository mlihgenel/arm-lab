import { render, screen } from "@testing-library/react";
import { expect, test } from "vitest";
import { Chart } from "./Chart";

const lines = (values: (number | null)[], other = values) => [
  { name: "Command", values, tone: "accent" as const }, { name: "Measured", values: other, tone: "ink" as const },
];
const path = (tone: string) => document.querySelector(`[data-tone=${tone}]`)!.getAttribute("d")!;

test("a value that is missing leaves a gap", () => {
  render(<Chart title="Pan" x={[0, 1, 2, 3, 4]} series={lines([0, 1, null, 1, 0])} />);
  expect(path("accent").match(/M/g)).toHaveLength(2);
});

test("a single value between two gaps is still seen", () => {
  render(<Chart title="Pan" x={[0, 1, 2]} series={lines([null, 1, null])} />);
  expect(path("accent")).toMatch(/M[\d. ]+h0/);
});

test("both lines have one scale, and it says its ends", () => {
  render(<Chart title="Pan" unit="°" x={[0, 1]} series={lines([0, 10], [-40, 20])} />);
  expect(screen.getByRole("figure", { name: "Pan" })).toHaveTextContent("20°");
  expect(screen.getByRole("figure", { name: "Pan" })).toHaveTextContent("-40°");
  const heights = (d: string) => [...d.matchAll(/[ML]\S+ ([\d.]+)/g)].map((found) => Number(found[1]));
  expect(heights(path("ink"))[0]).toBeGreaterThan(heights(path("accent"))[0]!); // -40 is under 0
});

test("a joint that stood still is a flat line in the middle, not noise over the whole height", () => {
  render(<Chart title="Pan" x={[0, 1, 2]} series={lines([5, 5.01, 5])} />);
  const heights = [...path("ink").matchAll(/[ML]\S+ ([\d.]+)/g)].map((found) => Number(found[1]));
  expect(Math.max(...heights) - Math.min(...heights)).toBeLessThan(5); // of 100
  expect(heights[0]).toBeCloseTo(50, 0);
});

test("without any value it is empty and does not fail", () => {
  render(<Chart title="Pan" x={[0, 1]} series={lines([null, null])} cursor={1} />);
  expect(path("ink")).toBe("");
});

test("small values keep their decimals and their movement", () => {
  render(<Chart title="Supply" unit=" V" digits={1} least={0.5} x={[0, 1]} series={[{ name: "Supply", tone: "ink", values: [11.8, 12.4] }]} />);
  expect(screen.getByRole("figure", { name: "Supply" })).toHaveTextContent("12.4 V");
  expect(screen.getByRole("figure", { name: "Supply" })).toHaveTextContent("11.8 V");
});

test("a value that cannot be negative has no scale under zero", () => {
  render(<Chart title="Delay" unit="" least={50} floor={0} x={[0, 1]} series={[{ name: "Delay", tone: "ink", values: [8, 12] }]} />);
  expect(screen.getByRole("figure", { name: "Delay" }).textContent).toBe("Delay500");
});
