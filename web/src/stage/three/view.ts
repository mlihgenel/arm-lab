import type { SafeArea } from "../../shell/safeArea";

const MIN_ZOOM = 0.4;

/** Where the picture moves (in pixels) and how small it gets, so that what is in its middle stays
 * in the middle of the part that no panel covers. */
export function framing(width: number, height: number, covered: SafeArea) {
  if (width <= 0 || height <= 0) return { x: 0, y: 0, zoom: 1 };
  const free = Math.min((width - covered.left - covered.right) / width, (height - covered.top - covered.bottom) / height);
  return {
    x: (covered.right - covered.left) / 2, y: (covered.bottom - covered.top) / 2,
    zoom: Math.min(1, Math.max(MIN_ZOOM, free * 1.15)),
  };
}
