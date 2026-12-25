import { useSyncExternalStore } from "react";

/** Whether the window is at least this wide. */
export function useWidth(least: number): boolean {
  const query = `(min-width: ${least}px)`;
  return useSyncExternalStore((tell) => {
    const media = matchMedia(query);
    media.addEventListener("change", tell);
    return () => media.removeEventListener("change", tell);
  }, () => matchMedia(query).matches);
}
