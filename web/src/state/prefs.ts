import { create } from "zustand";

const KEY = "armlab.panel";
export interface Prefs { graphics: "auto" | "high" | "low"; views: Record<string, { main?: string; grid?: boolean }>; turned: boolean; recorded: boolean; start: "home" | "operate" }
const defaults: Prefs = { graphics: "auto", views: {}, turned: false, recorded: false, start: "home" };

function read(): Prefs {
  try {
    const saved = JSON.parse(localStorage.getItem(KEY) ?? "{}");
    return {
      graphics: ["high", "low"].includes(saved.graphics) ? saved.graphics : "auto",
      views: saved.views && typeof saved.views === "object" ? saved.views : {},
      turned: saved.turned === true,
      recorded: saved.recorded === true,
      start: saved.start === "operate" ? "operate" : "home",
    };
  } catch { return defaults; }
}

/** Choices of this browser that are no secret and change nothing on the agent. */
export const usePrefs = create<Prefs>(read);
export function setPrefs(change: Partial<Prefs>) {
  usePrefs.setState(change);
  try { localStorage.setItem(KEY, JSON.stringify(usePrefs.getState())); } catch { /* storage unavailable */ }
}
