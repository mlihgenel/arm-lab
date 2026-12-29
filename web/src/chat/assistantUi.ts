import { create } from "zustand";
import { STAGE_PAGES, type Page } from "../routes";
import { setPrefs, usePrefs } from "../state/prefs";

const SPIN_MS = 850;
const TIP_MS = 5000;
let spinTimer: ReturnType<typeof setTimeout> | undefined;
let tipTimer: ReturnType<typeof setTimeout> | undefined;

interface AssistantUi {
  spinning: boolean; // only A turns once when shrinking to the bubble
  tip: boolean; // idle "Ask the assistant" shows for 5 s after shrinking
  revealSide: number; // increments when docking back on Operate/Record/Run so Side opens
  dockHeight: number; // measured floating dock height on Operate/Record/Run
  focusTarget: "window" | "bubble" | null; // explicit user form transition target
}
export const useAssistantUi = create<AssistantUi>(() => ({
  spinning: false, tip: false, revealSide: 0, dockHeight: 0, focusTarget: null,
}));

function clearTimers() {
  clearTimeout(spinTimer);
  clearTimeout(tipTimer);
}

export function openAssistantWindow() {
  clearTimers();
  useAssistantUi.setState({ spinning: false, tip: false, focusTarget: "window" });
  setPrefs({ assistantForm: "window" });
}

export function shrinkAssistant() {
  clearTimers();
  setPrefs({ assistantForm: "bubble" });
  useAssistantUi.setState({ spinning: true, tip: true, focusTarget: "bubble" });
  spinTimer = setTimeout(() => useAssistantUi.setState({ spinning: false }), SPIN_MS);
  tipTimer = setTimeout(() => useAssistantUi.setState({ tip: false }), TIP_MS);
}

export function dockAssistant(page: Page) {
  clearTimers();
  useAssistantUi.setState({ spinning: false, tip: false, focusTarget: null });
  const side = STAGE_PAGES.includes(page) ? { ...usePrefs.getState().side, [page]: "assistant" as const } : usePrefs.getState().side;
  setPrefs({ assistantForm: "dock", side });
  if (STAGE_PAGES.includes(page)) useAssistantUi.setState(({ revealSide }) => ({ revealSide: revealSide + 1 }));
}
