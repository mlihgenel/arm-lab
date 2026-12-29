import { useEffect } from "react";
import { useDraft } from "../pages/scenes/useDraft";
import { go, parseRoute } from "../routes";
import type { Item } from "../state/chat";
import { usePanel } from "../state/panel";
import { recordingNow } from "../state/recording";
import { useSettings } from "../state/settings";

const handled = new Set<string>();
const holds = new Set<symbol>();

export function resetPanelOpen() {
  handled.clear();
  holds.clear();
}

/** Keeps `panel_open` on this page while a form has local edits, an in-flight request, or a one-time secret. */
export function useKeepPage(active: boolean) {
  useEffect(() => {
    if (!active) return;
    const key = Symbol();
    holds.add(key);
    return () => { holds.delete(key); };
  }, [active]);
}

/** True when leaving this page now would drop unsaved work, hide a modal, or interrupt a recording. */
export function panelOpenBlocked(): boolean {
  if (holds.size > 0) return true;
  const status = usePanel.getState().status;
  if (status && (recordingNow(status) || status.mode === "setup")) return true;
  if (typeof document !== "undefined" && document.querySelector("dialog[open]")) return true;
  if (useDraft.getState().dirty) return true;
  const settings = useSettings.getState();
  if (Object.keys(settings.draft).length > 0 || settings.limit !== null || settings.busy !== null) return true;
  const { page, parts } = parseRoute(location.hash);
  if (page === "training" && parts[0] === "new" && Boolean(parts[1])) return true;
  if (page === "datasets" && (parts[0] === "add" || parts[0] === "merge")) return true;
  return false;
}

/** Opens the page returned by a completed `panel_open` step once, only when safe. */
export function applyPanelOpen(turnId: string, items: Item[]) {
  items.forEach((item, index) => {
    if (item.kind !== "step" || item.tool !== "panel_open" || item.ok !== true) return;
    if (!item.link?.startsWith("/#/")) return;
    const key = `${turnId}:${index}`;
    if (handled.has(key)) return;
    handled.add(key);
    if (!panelOpenBlocked()) go(item.link.slice(3));
  });
}
