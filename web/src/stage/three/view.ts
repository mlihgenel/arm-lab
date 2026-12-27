import type { PerspectiveCamera, Vector3 } from "three";
import type { OrbitControls } from "three/addons/controls/OrbitControls.js";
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

const EDGE_PX = 30;
const ROW_PX = 90; // the row with the views is over the picture
const BACK = 1.05; // one step away

/** Go away from what is looked at until all of the points are before the eye, in the part that no panel covers. */
export function goBack(camera: PerspectiveCamera, controls: OrbitControls, points: Vector3[], { clientWidth: width, clientHeight: height }: HTMLElement, covered: SafeArea) {
  if (!points.length || !width || !height) return;
  const seen = () => {
    camera.updateMatrixWorld();
    return points.every((point) => {
      const at = point.clone().project(camera);
      const [x, y] = [((at.x + 1) / 2) * width, ((1 - at.y) / 2) * height];
      return at.z < 1 && x > covered.left + EDGE_PX && x < width - covered.right - EDGE_PX && y > covered.top + ROW_PX && y < height - covered.bottom - EDGE_PX;
    });
  };
  const way = camera.position.clone().sub(controls.target);
  while (!seen() && way.length() * BACK <= controls.maxDistance) camera.position.copy(controls.target).add(way.multiplyScalar(BACK));
  controls.update();
}
