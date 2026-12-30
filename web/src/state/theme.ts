import { useSyncExternalStore } from "react";

export type Theme = "auto" | "light" | "dark";
const KEY = "armlab.theme"; // also read by public/theme.js and the list of devices (js/theme.js)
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

const SYSTEM = "(prefers-color-scheme: dark)";
const systemIsDark = () => matchMedia(SYSTEM).matches;
function followSystem(tell: () => void) {
  const media = matchMedia(SYSTEM);
  media.addEventListener("change", tell);
  return () => media.removeEventListener("change", tell);
}
/** Whether the panel is dark now, by its own choice or the system's. */
export function useDark(): boolean {
  const theme = useTheme();
  const system = useSyncExternalStore(followSystem, systemIsDark);
  return theme === "auto" ? system : theme === "dark";
}
