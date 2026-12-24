import { useEffect } from "react";

interface Keys { next: () => void; redo: () => void; finish: () => void }

/** Enter or → goes on, ← asks to redo, Esc asks to finish. Space stays the emergency stop. */
export function useRecordKeys({ next, redo, finish }: Keys) {
  useEffect(() => {
    const press = (event: KeyboardEvent) => {
      // Prevented: the 3D view turned, because it has the focus.
      if (event.defaultPrevented || event.repeat || event.ctrlKey || event.metaKey || event.altKey || document.querySelector("dialog[open]")) return;
      const at = event.target instanceof Element ? event.target : document.body;
      if (at.closest("input, textarea, select, [contenteditable], [role=radiogroup], [role=menu]")) return;
      if (event.key === "Enter" && at.closest("button, a")) return; // it presses that one
      const act = { Enter: next, ArrowRight: next, ArrowLeft: redo, Escape: finish }[event.key];
      if (!act) return;
      event.preventDefault();
      act();
    };
    window.addEventListener("keydown", press);
    return () => window.removeEventListener("keydown", press);
  });
}
