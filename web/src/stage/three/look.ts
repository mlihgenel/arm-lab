import {
  BoxGeometry, Color, DirectionalLight, Fog, GridHelper, HemisphereLight, Mesh, MeshBasicMaterial, MeshStandardMaterial,
  PlaneGeometry, PMREMGenerator, Scene, SpotLight, SRGBColorSpace, type Texture, type WebGLRenderer,
} from "three";
import type { LightSource, SceneLight } from "../../state/scene3d";

// WebGL cannot read the CSS variables of tokens.css; `bg` is its --bg in light, --surface in dark.
export const LOOKS = {
  light: { bg: 0xdfe2e7, grid: 0xc3c8d0, print: 0xefefec, motor: 0x2a2c33, ground: 0xb6b2a8, room: 0xb9bec6, hemi: 0.16, sun: 3.1, env: 0.3, exposure: 1 },
  dark: { bg: 0x15171b, grid: 0x3a3e46, print: 0xe4e4e0, motor: 0x1d1f25, ground: 0x1a1c21, room: 0x30343c, hemi: 0.4, sun: 2.6, env: 0.42, exposure: 1.05 },
};
export type Theme = keyof typeof LOOKS;
const GHOST = 0xff7a2f;
const TABLE_FLOOR = -0.6;

const WITHOUT_STUDIO = 1.5; // more light from the sky then

// The recorded pictures add light up as it is written, this view as light does: with these both look about the same.
const FULL = Math.PI; // so bright shows a colour as it is
const CURVE = 1.6;
const AROUND = { hemi: 2.4, env: 0.5 }; // for what comes from all sides
const [MIST_M, MIST_DEEP_M] = [1.3, 1.9]; // where the floor begins to fade
const READY_M = 1.4; // that of a look comes from one direction, not from a place

/** One light of a scene. */
function lit({ width }: LightSource): DirectionalLight | SpotLight {
  const light = width === null ? new DirectionalLight() : new SpotLight(0xffffff, 1, 0, 1, 0.7, 0);
  Object.assign(light.shadow.camera, width === null ? { left: -0.7, right: 0.7, top: 0.7, bottom: -0.7, near: 0.1, far: 3 } : { near: 0.03, far: 5 });
  Object.assign(light.shadow, { radius: 3, bias: -0.0004, normalBias: 0.002 });
  return light;
}
/** It is as the scene says; the arm has z up and the stage y. */
function set(light: DirectionalLight | SpotLight, { pos, to, color, width }: LightSource) {
  const most = Math.max(...color, 1e-6);
  light.color.setRGB(color[0] / most, color[1] / most, color[2] / most, SRGBColorSpace);
  light.intensity = FULL * most ** CURVE;
  if (light instanceof SpotLight) light.angle = (width! * Math.PI) / 360;
  light.target.position.set(to[0], to[2], -to[1]);
  light.position.set(pos[0], pos[2], -pos[1]);
  if (light instanceof DirectionalLight) light.position.sub(light.target.position).setLength(READY_M).add(light.target.position);
}

/** Soft light from all around, made of a few bright walls: no picture file is needed. */
function studioLight(gl: WebGLRenderer, theme: Theme): Texture {
  const room = new Scene();
  room.background = new Color(LOOKS[theme].room);
  const wall = (x: number, y: number, z: number, width: number, height: number, depth: number, light: number) => {
    const mesh = new Mesh(new BoxGeometry(width, height, depth), new MeshBasicMaterial({ color: new Color(light, light, light) }));
    mesh.position.set(x, y, z);
    room.add(mesh);
  };
  wall(0, 5, 0, 5, 0.1, 5, 9);
  wall(-5, 2, 2, 0.1, 3, 4, 4);
  wall(4, 2, -4, 4, 3, 0.1, 3);
  wall(0, -5, 0, 20, 0.1, 20, 0.35);
  const maker = new PMREMGenerator(gl);
  const { texture } = maker.fromScene(room, 0.05);
  maker.dispose();
  room.traverse((node) => { if (node instanceof Mesh) { node.geometry.dispose(); node.material.dispose(); } });
  return texture;
}

/** Light, floor and materials of the stage. */
export class Look {
  readonly print = new MeshStandardMaterial({ roughness: 0.62 });
  readonly motor = new MeshStandardMaterial({ roughness: 0.38, metalness: 0.15 });
  readonly marked = new MeshStandardMaterial({ color: GHOST, roughness: 0.6 });
  // Behind the solid arm where both are in the same place, so equal poses do not flicker.
  readonly ghost = new MeshStandardMaterial({
    color: GHOST, transparent: true, opacity: 0.3, depthWrite: false, roughness: 0.8,
    polygonOffset: true, polygonOffsetFactor: 6, polygonOffsetUnits: 60,
  });
  private readonly floor = new MeshStandardMaterial({ roughness: 1 });
  private readonly unlit = new MeshBasicMaterial(); // the floor belongs to the panel, not to the scene
  private readonly sky = new HemisphereLight(0xffffff);
  private readonly sun = new DirectionalLight(0xfff4e6);
  private own: { light: SceneLight; lamps: (DirectionalLight | SpotLight)[] } | null = null;
  private sharp = 0; // pixels of a shadow
  private theme: Theme = "light";
  private readonly fog = new Fog(0, MIST_M, MIST_M + MIST_DEEP_M);
  private grid: GridHelper | null = null;
  private readonly plane: Mesh;
  private table = false;
  private plain = false;
  /** The light from all around. Without a graphics card it holds the page, E-STOP included, for a second or more. */
  rich = true;

  constructor(private readonly gl: WebGLRenderer, private readonly scene: Scene) {
    const plane = this.plane = new Mesh(new PlaneGeometry(12, 12), this.floor);
    plane.rotation.x = -Math.PI / 2;
    plane.receiveShadow = true;
    this.sun.position.set(-0.35, 1.15, 0.75);
    this.sun.target.position.set(0.2, 0, 0);
    const { shadow } = this.sun;
    Object.assign(shadow.camera, { left: -0.7, right: 0.7, top: 0.7, bottom: -0.7, near: 0.1, far: 3 });
    shadow.radius = 5;
    shadow.bias = -0.0004;
    shadow.normalBias = 0.002;
    scene.add(plane, this.sky, this.sun, this.sun.target);
  }

  /** The light of a scene in place of this one; null: this one again. */
  setLight(light: SceneLight | null) {
    if (light === (this.own?.light ?? null)) return;
    const { own, scene } = this;
    const sources = light?.sources ?? [];
    // While one is pulled they stay: new ones would need new shadows for every step.
    const same = own?.lamps.length === sources.length && own.lamps.every((lamp, n) => lamp instanceof SpotLight === (sources[n]!.width !== null));
    const lamps = same ? own.lamps : sources.map(lit);
    this.own = light && { light, lamps };
    if (!same) {
      for (const lamp of own?.lamps ?? []) { scene.remove(lamp, lamp.target); lamp.dispose(); }
      for (const lamp of lamps) scene.add(lamp, lamp.target);
    }
    lamps.forEach((lamp, n) => set(lamp, sources[n]!));
    this.shine();
    this.shadows(this.sharp);
  }
  private shine() {
    const { scene, own } = this;
    const look = LOOKS[this.theme];
    this.sun.visible = own === null;
    this.plane.material = own ? this.unlit : this.floor;
    this.sun.intensity = look.sun;
    if (!own) {
      this.sky.color.setHex(0xffffff);
      this.sky.groundColor.setHex(this.rich ? look.ground : look.bg);
      this.sky.intensity = look.hemi + (this.rich ? 0 : WITHOUT_STUDIO);
      scene.environmentIntensity = look.env;
      return;
    }
    const [red, green, blue] = own.light.ambient;
    const most = Math.max(red, green, blue, 1e-6);
    this.sky.color.setRGB(red / most, green / most, blue / most, SRGBColorSpace);
    this.sky.groundColor.copy(this.sky.color).multiplyScalar(0.7);
    this.sky.intensity = AROUND.hemi * most ** CURVE * FULL * (this.rich ? 0.5 : 1);
    scene.environmentIntensity = AROUND.env * most;
  }

  set(theme: Theme) {
    this.theme = theme;
    const { scene } = this;
    const look = LOOKS[theme];
    this.print.color.setHex(look.print);
    this.motor.color.setHex(look.motor);
    this.floor.color.setHex(look.bg);
    this.unlit.color.setHex(look.bg);
    this.gl.toneMappingExposure = look.exposure;
    scene.background = new Color(look.bg);
    scene.fog = this.fog;
    this.fog.color.setHex(look.bg);
    scene.environment?.dispose();
    scene.environment = this.rich ? this.studio(theme) : null;
    this.shine();
    if (this.grid) { scene.remove(this.grid); this.grid.dispose(); }
    this.grid = new GridHelper(1.2, 24, look.grid, look.grid);
    this.grid.position.y = 0.0008;
    this.grid.visible = !this.table && !this.plain;
    scene.add(this.grid);
  }

  private studio(theme: Theme) { return studioLight(this.gl, theme); }

  /** From so far away one still sees the table: the edge of the floor fades behind it. */
  clear(distance: number) {
    this.fog.near = Math.max(MIST_M, distance + 0.8);
    this.fog.far = this.fog.near + MIST_DEEP_M;
  }

  /** The solid arm, see-through or not. */
  thin(yes: boolean) {
    if (this.print.transparent === yes) return;
    for (const material of [this.print, this.motor]) { material.transparent = yes; material.opacity = yes ? 0.35 : 1; material.needsUpdate = true; }
  }

  /** With a table the floor is below it, and the grid would only be in the way. */
  setTable(there: boolean) {
    this.table = there;
    this.plane.position.y = there ? TABLE_FLOOR : 0;
    if (this.grid) this.grid.visible = !there && !this.plain;
  }
  /** Without the lines on the floor. */
  setPlain(plain: boolean) { this.plain = plain; this.setTable(this.table); }

  shadows(size: number) {
    this.sharp = size;
    this.sun.castShadow = size > 0;
    this.own?.lamps.forEach((lamp, n) => { lamp.castShadow = size > 0 && this.own!.light.sources[n]!.shadow; });
    for (const { shadow } of [this.sun, ...(this.own?.lamps ?? [])]) {
      if (!size || shadow.mapSize.x === size) continue;
      shadow.mapSize.set(size, size);
      shadow.map?.dispose();
      shadow.map = null;
    }
  }
}
