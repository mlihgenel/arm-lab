import { useSyncExternalStore } from "react";

export type Theme = "auto" | "light" | "dark";
const KEY = "armlab.theme"; // also read by public/theme.js and the current panel
const listeners = new Set<() => void>();

const current = (): Theme => (document.documentElement.dataset.theme as Theme | undefined) ?? "auto";
export function setTheme(theme: Theme) {
  if (theme === "auto") delete document.documentElement.dataset.theme;
  else document.documentElement.dataset.theme = theme;
  try { localStorage.setItem(KEY, theme); } catch { /* storage unavailable */ }
  listeners.forEach((tell) => tell());
}
export const useTheme = () => useSyncExternalStore((tell) => {
  listeners.add(tell);
  return () => listeners.delete(tell);
}, current);
