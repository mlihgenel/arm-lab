import {
  BoxGeometry, Color, DirectionalLight, Fog, GridHelper, HemisphereLight, Mesh, MeshBasicMaterial, MeshStandardMaterial,
  PlaneGeometry, PMREMGenerator, Scene, type Texture, type WebGLRenderer,
} from "three";

// WebGL cannot read the CSS variables of tokens.css; `bg` is its --bg in light, --surface in dark.
export const LOOKS = {
  light: { bg: 0xdfe2e7, grid: 0xc3c8d0, print: 0xefefec, motor: 0x2a2c33, ground: 0xb6b2a8, room: 0xb9bec6, hemi: 0.16, sun: 3.1, env: 0.3, exposure: 1 },
  dark: { bg: 0x15171b, grid: 0x3a3e46, print: 0xe4e4e0, motor: 0x1d1f25, ground: 0x1a1c21, room: 0x30343c, hemi: 0.4, sun: 2.6, env: 0.42, exposure: 1.05 },
};
export type Theme = keyof typeof LOOKS;
const GHOST = 0xff7a2f;
const TABLE_FLOOR = -0.6;

const WITHOUT_STUDIO = 1.5; // more light from the sky then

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
  private readonly sky = new HemisphereLight(0xffffff);
  private readonly sun = new DirectionalLight(0xfff4e6);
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

  set(theme: Theme) {
    const { scene } = this;
    const look = LOOKS[theme];
    this.print.color.setHex(look.print);
    this.motor.color.setHex(look.motor);
    this.floor.color.setHex(look.bg);
    this.sky.groundColor.setHex(this.rich ? look.ground : look.bg);
    this.sky.intensity = look.hemi + (this.rich ? 0 : WITHOUT_STUDIO);
    this.sun.intensity = look.sun;
    this.gl.toneMappingExposure = look.exposure;
    scene.background = new Color(look.bg);
    scene.fog = new Fog(look.bg, 1.3, 3.2);
    scene.environment?.dispose();
    scene.environment = this.rich ? this.studio(theme) : null;
    scene.environmentIntensity = look.env;
    if (this.grid) { scene.remove(this.grid); this.grid.dispose(); }
    this.grid = new GridHelper(1.2, 24, look.grid, look.grid);
    this.grid.position.y = 0.0008;
    this.grid.visible = !this.table && !this.plain;
    scene.add(this.grid);
  }

  private studio(theme: Theme) { return studioLight(this.gl, theme); }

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
    const { shadow } = this.sun;
    this.sun.castShadow = size > 0;
    if (!size || shadow.mapSize.x === size) return;
    shadow.mapSize.set(size, size);
    shadow.map?.dispose();
    shadow.map = null;
  }
}
