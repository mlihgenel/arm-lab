import { useEffect } from "react";
import { create } from "zustand";
import { text } from "../text/en";
import { sample } from "./measure";
import { cameraProblem, usePanel } from "./panel";
import { stateName } from "./stateName";

export interface Event { id: number; at: Date; text: string; error: boolean; count: number }
const KEPT = 200;
let id = 0;
/** What this tab saw happen, newest first. It is gone with the tab. */
export const useEvents = create<{ events: Event[] }>(() => ({ events: [] }));
export const resetEvents = () => useEvents.setState({ events: [] });
export function recordEvent(said: string, error = false) {
  useEvents.setState(({ events: [last, ...rest] }) => ({
    events: last?.text === said && last.error === error ? [{ ...last, at: new Date(), count: last.count + 1 }, ...rest]
      : [{ id: ++id, at: new Date(), text: said, error, count: 1 }, ...(last ? [last, ...rest] : [])].slice(0, KEPT),
  }));
}
const add = recordEvent;

/** Every status is measured, also while the diagnostics are closed. */
export function watchMeasure() {
  const take = (status = usePanel.getState().status) => { if (status) sample(status); };
  take();
  return usePanel.subscribe((panel, before) => { if (panel.status !== before.status) take(panel.status); });
}
export const useWatchDevice = () => useEffect(() => {
  const offs = [watchMeasure(), watchEvents()];
  return () => offs.forEach((off) => off());
}, []);

/** Watches the whole time, so that the log is there when somebody opens it. */
export const watchEvents = () => usePanel.subscribe((panel, before) => {
  if (panel.link !== before.link && panel.link !== "connecting" && before.link !== "connecting") {
    if (panel.link === "lost") add(text.diagnostics.log.lost, true); else add(text.diagnostics.log.back);
  }
  if (panel.notices !== before.notices) {
    const known = new Set(before.notices.map((notice) => notice.id));
    for (const notice of panel.notices) if (!known.has(notice.id)) add(notice.text, notice.tone === "stop");
  }
  const now = panel.status, then = before.status;
  if (!now || !then || now === then) return;
  if (now.worker_stale && !then.worker_stale) add(text.banner.stale, true);
  if (now.state !== then.state) add(stateName(now), ["ERROR", "ESTOP"].includes(now.state));
  const problems = Object.keys(now.cameras).map((name) => [name, cameraProblem(now, name), cameraProblem(then, name)] as const);
  for (const [name, problem, old] of problems) if (problem && problem !== old) add(text.diagnostics.camera(name, problem), true);
  const said = problems.some(([, problem]) => problem === now.message) ? null : now.message;
  if ((now.failure_hint && now.failure_hint !== then.failure_hint) || (said && said !== then.message)) {
    add([now.failure_hint && text.hints[now.failure_hint], said].filter(Boolean).join(" "), now.failure_hint !== null || now.state === "ERROR");
  }
});
