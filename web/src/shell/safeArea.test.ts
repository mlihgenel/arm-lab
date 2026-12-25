import { expect, test } from "vitest";
import { safeArea } from "./safeArea";

test("the free part of the stage is between the panels", () => {
  const stage = new DOMRect(88, 0, 1278, 768);
  const over = { top: 64, panel: new DOMRect(1034, 80, 312, 500), bottom: [new DOMRect(800, 700, 500, 48), new DOMRect(0, 0, 0, 0)] };
  expect(safeArea(stage, over)).toEqual({ left: 0, top: 64, right: 332, bottom: 68 });
  // The list on the left has 20 px of room on its right side for its shadow.
  expect(safeArea(stage, { ...over, aside: new DOMRect(88, 80, 276, 600) }).left).toBe(256);
});
