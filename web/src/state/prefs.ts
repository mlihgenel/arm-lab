import { create } from "zustand";

const KEY = "armlab.panel";
export type AssistantForm = "dock" | "window" | "bubble";
export interface WindowRect { x: number; y: number; w: number; h: number }
export interface BubblePos { x: number; y: number }
export interface Prefs {
  graphics: "auto" | "high" | "low";
  views: Record<string, { main?: string; grid?: boolean }>;
  turned: boolean; recorded: boolean; start: "home" | "operate"; sway: boolean | null;
  side: Record<string, "assistant" | "controls">;
  chat: string | null; assistant: boolean; marksOff: string | null;
  assistantForm: AssistantForm; assistantWindow: WindowRect | null; assistantBubble: BubblePos | null;
}
const defaults: Prefs = {
  graphics: "auto", views: {}, turned: false, recorded: false, start: "home", sway: null,
  side: {}, chat: null, assistant: false, marksOff: null,
  assistantForm: "dock", assistantWindow: null, assistantBubble: null,
};

const FORMS: readonly AssistantForm[] = ["dock", "window", "bubble"];
const isObj = (v: unknown): v is Record<string, unknown> => Boolean(v) && typeof v === "object" && !Array.isArray(v);
const isNum = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v);
function readSide(raw: unknown): Record<string, "assistant" | "controls"> {
  if (!isObj(raw)) return {};
  const out: Record<string, "assistant" | "controls"> = {};
  for (const [k, v] of Object.entries(raw)) if (v === "assistant" || v === "controls") out[k] = v;
  return out;
}
function readRect(raw: unknown): WindowRect | null {
  if (!isObj(raw)) return null;
  const { x, y, w, h } = raw;
  return isNum(x) && isNum(y) && isNum(w) && isNum(h) && w > 0 && h > 0 ? { x, y, w, h } : null;
}
function readPos(raw: unknown): BubblePos | null {
  if (!isObj(raw)) return null;
  return isNum(raw.x) && isNum(raw.y) ? { x: raw.x, y: raw.y } : null;
}

function read(): Prefs {
  try {
    const saved = JSON.parse(localStorage.getItem(KEY) ?? "{}");
    if (!isObj(saved)) return defaults;
    return {
      graphics: saved.graphics === "high" || saved.graphics === "low" ? saved.graphics : "auto",
      views: isObj(saved.views) ? (saved.views as Prefs["views"]) : {},
      turned: saved.turned === true,
      recorded: saved.recorded === true,
      start: saved.start === "operate" ? "operate" : "home",
      sway: typeof saved.sway === "boolean" ? saved.sway : null, // null: as the system and this computer can
      side: readSide(saved.side), // by page
      chat: typeof saved.chat === "string" ? saved.chat : null, // the open one
      assistant: saved.assistant === true, // it was ready the last time: until the agent has answered
      marksOff: typeof saved.marksOff === "string" ? saved.marksOff : null, // the test whose marks were cleared
      assistantForm: FORMS.includes(saved.assistantForm as AssistantForm) ? (saved.assistantForm as AssistantForm) : "dock",
      assistantWindow: readRect(saved.assistantWindow),
      assistantBubble: readPos(saved.assistantBubble),
    };
  } catch { return defaults; }
}

/** Choices of this browser that are no secret and change nothing on the agent. */
export const usePrefs = create<Prefs>(read);
export function setPrefs(change: Partial<Prefs>) {
  const prev = usePrefs.getState();
  usePrefs.setState(change);
  try {
    const disk = read();
    const merged: Prefs = { ...disk, ...change };
    if (change.side) {
      const nextSide = { ...disk.side };
      for (const [k, v] of Object.entries(change.side)) {
        if (prev.side[k] !== v) nextSide[k] = v;
      }
      for (const k of Object.keys(prev.side)) {
        if (!(k in change.side)) delete nextSide[k];
      }
      merged.side = nextSide;
    }
    if (change.views) {
      const nextViews = { ...disk.views };
      for (const [k, v] of Object.entries(change.views)) {
        if (JSON.stringify(prev.views[k]) !== JSON.stringify(v)) nextViews[k] = v;
      }
      for (const k of Object.keys(prev.views)) {
        if (!(k in change.views)) delete nextViews[k];
      }
      merged.views = nextViews;
    }
    localStorage.setItem(KEY, JSON.stringify(merged));
  } catch { /* storage unavailable */ }
}
