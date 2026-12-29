import type { BubblePos, WindowRect } from "../state/prefs";

export const MIN_WIN_W = 320;
export const MIN_WIN_H = 360;
export const MAX_WIN_W = 560;
export const BUBBLE_SIZE = 76;
const RAIL_W = 88;
const TOP_BAR_H = 80;
const EDGE = 12;
const STAGE_BOTTOM = 100; // clears the floating dock and its Stop button
const OTHER_BOTTOM = 16;

export interface Viewport { w: number; h: number }

const clamp = (value: number, low: number, high: number) => Math.max(low, Math.min(value, Math.max(low, high)));

export function safeBounds(viewport: Viewport, stage: boolean, dockHeight?: number) {
  const minX = RAIL_W + 8;
  const minY = TOP_BAR_H;
  const maxRight = Math.max(minX + MIN_WIN_W, viewport.w - EDGE);
  const bottomPad = stage ? Math.max(STAGE_BOTTOM, (dockHeight ?? 0) + 28) : OTHER_BOTTOM;
  const maxBottom = Math.min(viewport.h - EDGE, Math.max(minY + 170, viewport.h - bottomPad));
  return { minX, minY, maxRight, maxBottom };
}

export function clampWindow(rect: WindowRect, viewport: Viewport, stage: boolean, dockHeight?: number): WindowRect {
  const { minX, minY, maxRight, maxBottom } = safeBounds(viewport, stage, dockHeight);
  const availW = maxRight - minX;
  const availH = Math.max(120, maxBottom - minY);
  const w = clamp(rect.w, Math.min(MIN_WIN_W, availW), Math.min(MAX_WIN_W, availW));
  const h = clamp(rect.h, Math.min(MIN_WIN_H, availH), availH);
  const x = clamp(rect.x, minX, maxRight - w);
  const y = clamp(rect.y, minY, maxBottom - h);
  return { x: Math.round(x), y: Math.round(y), w: Math.round(w), h: Math.round(h) };
}

export function defaultWindow(viewport: Viewport, stage: boolean, dockHeight?: number): WindowRect {
  const { maxBottom } = safeBounds(viewport, stage, dockHeight);
  const h = Math.min(552, Math.max(MIN_WIN_H, maxBottom - 128 - 24));
  return clampWindow({ x: 104, y: 128, w: 340, h }, viewport, stage, dockHeight);
}

export function defaultBubble(viewport: Viewport, stage: boolean, sideOpen: boolean, dockHeight?: number): BubblePos {
  if (!stage) return { x: RAIL_W + 20, y: Math.max(TOP_BAR_H, viewport.h - 20 - BUBBLE_SIZE) };
  const rightGap = sideOpen ? 384 : 20;
  const bottomPad = Math.max(STAGE_BOTTOM, (dockHeight ?? 0) + 28);
  return clampBubble({ x: viewport.w - rightGap - BUBBLE_SIZE, y: viewport.h - bottomPad - BUBBLE_SIZE }, viewport, true, dockHeight);
}

export function clampBubble(pos: BubblePos, viewport: Viewport, stage: boolean, dockHeight?: number): BubblePos {
  const { minX, minY, maxRight, maxBottom } = safeBounds(viewport, stage, dockHeight);
  return {
    x: Math.round(clamp(pos.x, minX, maxRight - BUBBLE_SIZE)),
    y: Math.round(clamp(pos.y, minY, maxBottom - BUBBLE_SIZE)),
  };
}

export function isMirrored(x: number, viewportW: number): boolean {
  return x < Math.min(400, viewportW / 2);
}
