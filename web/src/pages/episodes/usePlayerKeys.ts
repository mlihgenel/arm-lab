import { useEffect } from "react";
import type { Timeline } from "./timeline";

/** K plays, the arrows step through the frames and the episodes. Space stays the emergency stop. */
export function usePlayerKeys(timeline: Timeline, onStep: (by: number) => void) {
  useEffect(() => {
    const press = (event: KeyboardEvent) => {
      // Prevented: the 3D view turned, because it has the focus.
      if (event.defaultPrevented || event.ctrlKey || event.metaKey || event.altKey || document.querySelector("dialog[open]")) return;
      const at = event.target instanceof Element ? event.target : document.body;
      if (at.closest("input:not([type=range]), textarea, select, [contenteditable], [role=radiogroup], [role=menu]")) return;
      const by = event.shiftKey ? Math.round(timeline.fps) : 1;
      const step = (frames: number) => { timeline.pause(); timeline.seek(timeline.now.frame + frames); };
      const act = {
        k: () => { if (!event.repeat) timeline.toggle(); },
        arrowright: () => step(by), arrowleft: () => step(-by), arrowdown: () => onStep(1), arrowup: () => onStep(-1),
      }[event.key.toLowerCase()];
      if (!act) return;
      event.preventDefault();
      act();
    };
    window.addEventListener("keydown", press);
    return () => window.removeEventListener("keydown", press);
  });
}
