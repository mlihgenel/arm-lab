import { expect, test } from "vitest";
import { BUBBLE_SIZE, MIN_WIN_H, MIN_WIN_W, clampBubble, clampWindow, defaultBubble, defaultWindow, isMirrored } from "./windowGeometry";

test("window clamps to minimum size and stays inside safe viewport bounds", () => {
  const rect = clampWindow({ x: -50, y: 10, w: 200, h: 200 }, { w: 1366, h: 768 }, true);
  expect(rect.w).toBe(MIN_WIN_W);
  expect(rect.h).toBe(MIN_WIN_H);
  expect(rect.x).toBeGreaterThanOrEqual(96);
  expect(rect.y).toBeGreaterThanOrEqual(80);
  expect(rect.x + rect.w).toBeLessThanOrEqual(1366 - 12);
  expect(rect.y + rect.h).toBeLessThanOrEqual(768 - 100);
});

test("window is pulled back inside when viewport shrinks", () => {
  const rect = clampWindow({ x: 1500, y: 800, w: 420, h: 600 }, { w: 900, h: 700 }, true);
  expect(rect.x + rect.w).toBeLessThanOrEqual(900 - 12);
  expect(rect.y + rect.h).toBeLessThanOrEqual(700 - 100);
  expect(rect.x).toBeGreaterThanOrEqual(96);
  expect(rect.y).toBeGreaterThanOrEqual(80);
});

test("default window fits at 900, 1000, 1366 and 1920", () => {
  for (const [w, h] of [[900, 700], [1000, 700], [1366, 768], [1920, 1080]] as const) {
    const rect = defaultWindow({ w, h }, true);
    expect(rect.w).toBeGreaterThanOrEqual(MIN_WIN_W);
    expect(rect.h).toBeGreaterThanOrEqual(MIN_WIN_H);
    expect(rect.y).toBeGreaterThanOrEqual(80);
    expect(rect.y + rect.h).toBeLessThanOrEqual(h - 100);
  }
});

test("bubble starts above the dock on stage pages and at bottom-left on other pages", () => {
  const onStage = defaultBubble({ w: 1440, h: 900 }, true, true);
  expect(onStage.x).toBeGreaterThan(800);
  expect(onStage.y + BUBBLE_SIZE).toBeLessThanOrEqual(900 - 92);
  expect(isMirrored(onStage.x, 1440)).toBe(false);

  const onDatasets = defaultBubble({ w: 1440, h: 900 }, false, false);
  expect(onDatasets.x).toBe(108);
  expect(onDatasets.y + BUBBLE_SIZE).toBe(900 - 20);
  expect(isMirrored(onDatasets.x, 1440)).toBe(true);
});

test("bubble clamps inside safe bounds and mirrors on left half", () => {
  const pos = clampBubble({ x: 0, y: 10 }, { w: 1000, h: 700 }, true);
  expect(pos.x).toBeGreaterThanOrEqual(96);
  expect(pos.y).toBeGreaterThanOrEqual(80);
  expect(isMirrored(pos.x, 1000)).toBe(true);
  const far = clampBubble({ x: 9999, y: 9999 }, { w: 1000, h: 700 }, true);
  expect(far.x + BUBBLE_SIZE).toBeLessThanOrEqual(1000 - 12);
  expect(far.y + BUBBLE_SIZE).toBeLessThanOrEqual(700 - 100);
  expect(isMirrored(far.x, 1000)).toBe(false);
});

test("tall dockHeight pushes default and clamped window and bubble above the dock", () => {
  const dockHeight = 140;
  const maxBottom = 700 - (dockHeight + 28);
  const win = clampWindow({ x: 600, y: 600, w: 340, h: 520 }, { w: 900, h: 700 }, true, dockHeight);
  expect(win.y + win.h).toBeLessThanOrEqual(maxBottom);

  const defWin = defaultWindow({ w: 900, h: 700 }, true, dockHeight);
  expect(defWin.y + defWin.h).toBeLessThanOrEqual(maxBottom);

  const defBub = defaultBubble({ w: 1440, h: 700 }, true, false, dockHeight);
  expect(defBub.y + BUBBLE_SIZE).toBeLessThanOrEqual(maxBottom);

  const clampedBub = clampBubble({ x: 800, y: 650 }, { w: 900, h: 700 }, true, dockHeight);
  expect(clampedBub.y + BUBBLE_SIZE).toBeLessThanOrEqual(maxBottom);
});
