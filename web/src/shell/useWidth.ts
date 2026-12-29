import { useEffect, useState, useSyncExternalStore } from "react";

/** Whether the window is at least this wide. */
export function useWidth(least: number): boolean {
  const query = `(min-width: ${least}px)`;
  return useSyncExternalStore((tell) => {
    const media = matchMedia(query);
    media.addEventListener("change", tell);
    return () => media.removeEventListener("change", tell);
  }, () => matchMedia(query).matches);
}

/** Current viewport width and height, updated on resize. */
export function useViewport(): { w: number; h: number } {
  const [size, setSize] = useState(() => ({ w: window.innerWidth, h: window.innerHeight }));
  useEffect(() => {
    const onResize = () => setSize({ w: window.innerWidth, h: window.innerHeight });
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);
  return size;
}
