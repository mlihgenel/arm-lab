import { useSyncExternalStore } from "react";

export const PAGES = ["home", "operate", "record", "run", "datasets", "training", "scenes", "activity", "diagnostics", "settings"] as const;
/** The setup is reached from Settings, and shown by itself: it is not among the pages. */
export type Page = (typeof PAGES)[number] | "setup";
export const STAGE_PAGES: readonly Page[] = ["operate", "record", "run"];

/** Where the pages of the current panel went: bookmarks and open tabs still have its addresses. */
function movedTo(page: string, parts: string[]): string | null {
  if (page === "models") return parts[0] ? `#/training/model/${encodeURIComponent(parts[0])}` : "#/training/models";
  if (page === "experiments") return `#/training/experiments${parts[0] ? `/${encodeURIComponent(parts[0])}` : ""}`; // as the assistant names them
  return { control: "#/operate", simulation: "#/operate", jobs: "#/activity", health: "#/diagnostics" }[page] ?? null;
}
function decode(part: string) {
  try { return decodeURIComponent(part); } catch { return part; }
}
export function parseRoute(hash: string): { page: Page; parts: string[]; moved: string | null } {
  const match = /^#\/([a-z]+)(?:\/(.*))?$/.exec(hash);
  const parts = (match?.[2] ?? "").split("/").filter(Boolean).map(decode);
  const page = [...PAGES, "setup" as const].find((name) => name === match?.[1]);
  if (page) return { page, parts, moved: null };
  return { page: "home", parts: [], moved: match && /^(models|experiments|control|simulation|jobs|health)$/.test(match[1]!) ? movedTo(match[1]!, parts) : null };
}

const subscribe = (tell: () => void) => {
  window.addEventListener("hashchange", tell);
  return () => window.removeEventListener("hashchange", tell);
};
export const useRoute = () => parseRoute(useSyncExternalStore(subscribe, () => location.hash));
export const go = (path: string) => { location.hash = `#/${path}`; };
