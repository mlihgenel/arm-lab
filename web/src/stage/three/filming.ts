import { Matrix4, PerspectiveCamera, Vector3, type Object3D, type Scene, type WebGLRenderer } from "three";
import type { SceneCamera } from "../../state/scene3d";

/** One place of the page that shows what a camera of the scene sees. */
export interface Film { canvas: HTMLCanvasElement; seen: SceneCamera; size: [width: number, height: number]; camera: PerspectiveCamera; width: number; height: number }

export function filmed(canvas: HTMLCanvasElement, seen: SceneCamera, size: [number, number], holder: Object3D): Film {
  const camera = new PerspectiveCamera(seen.fovy, seen.aspect ?? size[0] / size[1], 0.01, 20);
  const [right, up] = [new Vector3(...seen.right), new Vector3(...seen.up)];
  camera.position.set(...seen.pos);
  camera.quaternion.setFromRotationMatrix(new Matrix4().makeBasis(right, up, right.clone().cross(up)));
  holder.add(camera);
  return { canvas, seen, size, camera, width: 0, height: 0 };
}

/** The largest picture of its shape that fits where it is shown. */
export function fit(film: Film, ratio: number) {
  const { canvas, size: [width, height] } = film;
  const scale = Math.min(canvas.clientWidth / width, canvas.clientHeight / height) * ratio;
  film.width = Math.round(width * scale);
  film.height = Math.round(height * scale);
  if (canvas.width !== film.width || canvas.height !== film.height) Object.assign(canvas, { width: film.width, height: film.height });
}

/** Draws into a corner of the one WebGL canvas and copies it from there, before the canvas gets its own picture. */
export function shoot(gl: WebGLRenderer, scene: Scene, films: Iterable<Film>, ratio: number) {
  for (const { canvas, camera, width, height } of films) {
    if (!width || !height) continue;
    gl.setViewport(0, 0, width / ratio, height / ratio);
    gl.render(scene, camera);
    gl.shadowMap.autoUpdate = false; // nothing moves between the pictures of one moment
    canvas.getContext("2d")?.drawImage(gl.domElement, 0, gl.domElement.height - height, width, height, 0, 0, width, height);
  }
}
