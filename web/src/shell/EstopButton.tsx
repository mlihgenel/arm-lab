import { Octagon } from "lucide-react";
import { useEffect } from "react";
import { pressEstop, usePanel } from "../state/panel";
import { text } from "../text/en";
import css from "./EstopButton.module.css";

/** Always enabled: with a lost link the request may still get through. */
export function EstopButton() {
  const state = usePanel((panel) => panel.estop);
  const known = state === "sending" || state === "confirmed" ? text.estop[state] : text.estop.label;
  return (
    <button type="button" className={css.estop} title={text.estop.title} data-state={state} onClick={() => void pressEstop()}>
      <Octagon size={18} strokeWidth={2} aria-hidden /><span aria-live="assertive">{known}</span>
    </button>
  );
}

const NOT_TEXT = ["checkbox", "radio", "button", "submit", "reset", "range", "color", "file", "image"];
function isTextEntry(target: EventTarget | null) {
  if (!(target instanceof HTMLElement)) return false;
  // No message begins with a space: while the assistant moves the arm, its empty box types none.
  if (target instanceof HTMLTextAreaElement && target.dataset.spaceStops !== undefined && !target.value) return false;
  if (target.isContentEditable || target instanceof HTMLTextAreaElement) return true;
  return target instanceof HTMLInputElement && !NOT_TEXT.includes(target.type);
}

/** Space is an emergency stop everywhere except where it types. It never presses the button that
 * has the focus: browsers do that on key up, so that one is taken too. */
export function useSpaceIsEstop() {
  useEffect(() => {
    let taken = false;
    const down = (event: KeyboardEvent) => {
      if (event.code !== "Space" || event.ctrlKey || event.metaKey || event.altKey || isTextEntry(event.target)) return;
      event.preventDefault();
      event.stopPropagation();
      taken = true;
      if (!event.repeat) void pressEstop();
    };
    const up = (event: KeyboardEvent) => {
      if (event.code !== "Space" || !taken) return;
      taken = false;
      event.preventDefault();
    };
    window.addEventListener("keydown", down, true);
    window.addEventListener("keyup", up, true);
    return () => {
      window.removeEventListener("keydown", down, true);
      window.removeEventListener("keyup", up, true);
    };
  }, []);
}
