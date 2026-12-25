import { expect, test } from "vitest";
import { evenTicks, logTicks, nearest, plot, type Curve } from "./plot";

const size = { width: 600, height: 240, first: 0, last: 1000 };
const curve = (rows: [number, number | null][], spacing = 100): Curve => ({ spacing, points: rows.map(([step, y]) => ({ step, x: step, y })) });
const moves = (path: string) => path.match(/M/g)?.length ?? 0;

test("lines break at missing steps", () => {
  const whole = plot([curve([[100, 5], [200, 4], [300, 3], [400, 2]])], size)!;
  const holed = plot([curve([[100, 5], [200, 4], [500, 3], [600, 2]])], size)!;
  expect(moves(whole.lines[0]!.path)).toBe(1);
  expect(moves(holed.lines[0]!.path)).toBe(2);
});
test("a value that was not a number breaks the line, and one alone is a dot", () => {
  const { lines } = plot([curve([[100, 5], [200, null], [300, 3], [400, 2]])], size)!;
  expect(moves(lines[0]!.path)).toBe(1);
  expect(lines[0]!.dots).toHaveLength(1);
});
test("a broken number between two near points still breaks the line", () => {
  const { lines } = plot([curve([[200, 5], [400, 4], [500, null], [600, 3], [800, 2]], 200)], size)!; // an extra mark, as the agent sends it
  expect(moves(lines[0]!.path)).toBe(2);
  expect(lines[0]!.gap).toBe(false); // no line of the log is missing
});
test("each line keeps its own steps: nothing is made up between them", () => {
  const drawn = plot([curve([[200, 5], [400, 4]], 200), curve([[50, 6], [100, 5], [150, 4]], 50)], size)!;
  expect(drawn.lines[0]!.at.map(({ step }) => step)).toEqual([200, 400]);
  expect(drawn.lines[1]!.at.map(({ step }) => step)).toEqual([50, 100, 150]);
});
test("all lines share one scale", () => {
  const { lines } = plot([curve([[100, 1], [200, 1]]), curve([[100, 10], [200, 10]])], { ...size, scale: "linear" })!;
  expect(lines[0]!.at[0]!.py).toBeGreaterThan(lines[1]!.at[0]!.py);
});
test("a line without values takes no part, and nothing to draw is null", () => {
  expect(plot([curve([])], size)).toBeNull();
  expect(plot([curve([]), curve([[100, 2], [200, 1]])], size)!.lines[0]!.path).toBe("");
});
test("zero has no place on a log scale: it becomes linear", () => {
  expect(plot([curve([[100, 0], [200, 1]])], { ...size, scale: "log" })!.scale).toBe("linear");
  expect(plot([curve([[100, 0.5], [200, 1]])], { ...size, scale: "log" })!.scale).toBe("log");
});
test("points outside the training and broken numbers are not drawn", () => {
  const { lines } = plot([curve([[-100, 1], [100, 2], [200, 1e300], [300, 1], [1100, 9]])], size)!;
  expect(lines[0]!.at.map(({ step }) => step)).toEqual([100, 300]);
});
test("ticks are round numbers", () => {
  expect(evenTicks(0, 20000, 6, true)).toEqual([0, 5000, 10000, 15000, 20000]);
  expect(evenTicks(0, 0.3, 4)).toEqual([0, 0.1, 0.2, 0.3]);
  expect(evenTicks(3, 3, 5)).toEqual([3]);
  expect(logTicks(0.09, 6, 5)).toEqual([0.1, 1]);
  expect(logTicks(1.1, 1.4, 5).length).toBeGreaterThan(1);
});
test("the nearest point is found, unless none is near", () => {
  const line = plot([curve([[100, 5], [200, 4]])], size)!.lines[0]!;
  expect(nearest(line.at, line.at[1]!.px + 3)?.step).toBe(200);
  expect(nearest(line.at, line.at[1]!.px + 40, 12)).toBeNull();
  expect(nearest([], 5)).toBeNull();
});
test("a flat line stays inside the plot", () => {
  for (const scale of ["log", "linear"] as const) {
    const { lines, plot: area } = plot([curve([[100, 2], [200, 2]])], { ...size, scale })!;
    expect(lines[0]!.at[0]!.py).toBeGreaterThan(area.top);
    expect(lines[0]!.at[0]!.py).toBeLessThan(area.bottom);
  }
});
