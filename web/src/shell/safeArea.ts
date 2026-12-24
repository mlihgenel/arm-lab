import { createContext, use } from "react";

/** How much of the stage is covered, from each side, in CSS pixels. */
export interface SafeArea { left: number; top: number; right: number; bottom: number }
export const NOTHING_COVERED: SafeArea = { left: 0, top: 0, right: 0, bottom: 0 };
export const SafeAreaContext = createContext(NOTHING_COVERED);

/** The part of the stage that no panel covers: the 3D view keeps the arm in its middle. */
export const useSafeArea = () => use(SafeAreaContext);

export function safeArea(stage: DOMRect, over: { top: number; aside?: DOMRect | null; panel: DOMRect | null; bottom: DOMRect[] }): SafeArea {
  const covered = over.bottom.filter((box) => box.height > 0).map((box) => stage.bottom - box.top);
  return {
    left: over.aside && over.aside.width > 0 ? over.aside.right - stage.left - 20 : 0,
    top: over.top,
    right: over.panel && over.panel.width > 0 ? stage.right - over.panel.left : 0,
    bottom: Math.max(0, ...covered),
  };
}
