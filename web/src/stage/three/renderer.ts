import { ACESFilmicToneMapping, Group, PCFShadowMap, PerspectiveCamera, Scene, Spherical, Vector3, WebGLRenderer, type Object3D } from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import type { Joints } from "../../api/live";
import type { RobotDescription } from "../../api/types.gen";
import { NOTHING_COVERED, type SafeArea } from "../../shell/safeArea";
import { Arm, creased, type ArmModel } from "./arm";
import { Look, type Theme } from "./look";
import { LEVELS, Quality, type Graphics } from "./quality";
import { framing } from "./view";

const FRAME_MS = 1000 / 30 - 3; // at most 30 pictures a second; screens are not exactly on time
// Camera positions around the point looked at; the arm reaches about 0.4 m up and forward.
const VIEWS = { home: [0.62, 0.42, 0.68], front: [1, 0.12, 0.02], side: [0.02, 0.12, 1], top: [0.001, 1.1, 0.001] } as const;
export type ViewName = keyof typeof VIEWS;
const TARGET = new Vector3(0.12, 0.13, 0);
const TURN_RAD = 0.12;
const KEYS: Record<string, [turn: number, tilt: number, zoom: number]> = {
  ArrowLeft: [-TURN_RAD, 0, 1], ArrowRight: [TURN_RAD, 0, 1], ArrowUp: [0, -TURN_RAD, 1], ArrowDown: [0, TURN_RAD, 1],
  "+": [0, 0, 0.88], "=": [0, 0, 0.88], "-": [0, 0, 1.14],
};

/** The 3D view: the follower solid, the pose the leader asks for see-through. There is one for the
 * whole page. Its canvas moves to where it is shown, so WebGL starts only once. It draws only when
 * something changed. */
export class StageRenderer {
  private readonly scene = new Scene();
  private readonly camera = new PerspectiveCamera(32, 1, 0.01, 20);
  private readonly controls: OrbitControls;
  private readonly look: Look;
  private readonly follower: Arm;
  private readonly leader: Arm;
  private readonly sizes = new ResizeObserver(() => this.resize());
  private quality: Quality;
  private host: HTMLElement | null = null;
  private covered: SafeArea = NOTHING_COVERED;
  private theme: Theme = "light";
  private planned = 0;
  private last = 0;
  private leaderShown = false;
  private leaderKnown = false;

  constructor(private readonly gl: WebGLRenderer, private readonly robot: RobotDescription, model: ArmModel, parts: Object3D, graphics: Graphics) {
    gl.shadowMap.enabled = true;
    gl.shadowMap.type = PCFShadowMap;
    gl.toneMapping = ACESFilmicToneMapping;
    this.look = new Look(gl, this.scene);
    const { print, motor, ghost } = this.look;
    this.leader = new Arm(model, parts.clone(true), { print: ghost, motor: ghost }, false);
    this.follower = new Arm(model, parts, { print, motor }, true);
    this.leader.root.visible = false;
    const world = new Group();
    world.rotation.x = -Math.PI / 2; // the URDF is Z-up
    world.add(this.follower.root, this.leader.root);
    this.scene.add(world);
    this.controls = new OrbitControls(this.camera, gl.domElement);
    Object.assign(this.controls, { enableDamping: false, enablePan: false, minDistance: 0.25, maxDistance: 2, maxPolarAngle: Math.PI / 2 - 0.02 });
    this.controls.target.copy(TARGET);
    this.controls.addEventListener("change", () => this.draw());
    this.quality = new Quality(graphics);
    this.applyQuality();
    this.setView("home");
    gl.domElement.addEventListener("dblclick", () => this.setView("home"));
    gl.domElement.addEventListener("webglcontextrestored", () => this.setLook(this.theme));
  }

  attach(host: HTMLElement) {
    this.host = host;
    host.append(this.gl.domElement);
    this.sizes.observe(host);
    this.resize();
  }
  /** Only from the place it is in: the new place may have taken it already. */
  detach(host: HTMLElement) {
    this.sizes.unobserve(host);
    if (this.host !== host) return;
    this.host = null;
    this.gl.domElement.remove();
  }

  setJoints({ follower, leader }: Joints) {
    const moved = this.follower.pose(this.robot.joints, follower);
    const target = this.leader.pose(this.robot.joints, leader);
    this.leaderKnown = Object.keys(leader).length > 0;
    if (this.placeLeader() || moved || (target && this.leaderShown)) this.draw();
  }
  showLeader(shown: boolean) {
    this.leaderShown = shown;
    if (this.placeLeader()) this.draw();
  }
  private placeLeader() {
    const visible = this.leaderShown && this.leaderKnown;
    if (this.leader.root.visible === visible) return false;
    this.leader.root.visible = visible;
    return true;
  }

  setSafeArea(covered: SafeArea) { this.covered = covered; this.frameArm(); }
  setView(view: ViewName) {
    this.camera.position.fromArray(VIEWS[view]).add(TARGET);
    this.controls.update();
    this.draw();
  }
  setLook(theme: Theme) { this.theme = theme; this.look.set(theme); this.draw(); }
  setGraphics(graphics: Graphics) { this.quality = new Quality(graphics); this.applyQuality(); }

  /** Arrow keys and +/−. True when the key was one of them. */
  key(name: string): boolean {
    const step = KEYS[name];
    if (!step) return false;
    const around = new Spherical().setFromVector3(this.camera.position.clone().sub(TARGET));
    around.theta += step[0];
    around.phi = Math.min(this.controls.maxPolarAngle, around.phi + step[1]);
    around.radius *= step[2];
    around.makeSafe();
    this.camera.position.setFromSpherical(around).add(TARGET);
    this.controls.update(); // keeps the distance in its limits
    this.draw();
    return true;
  }

  private applyQuality() {
    const { shadow, pixelRatio } = LEVELS[this.quality.level];
    this.gl.setPixelRatio(Math.min(devicePixelRatio || 1, pixelRatio));
    this.look.shadows(shadow);
    this.resize();
  }
  private resize() {
    if (!this.host) return;
    const { clientWidth: width, clientHeight: height } = this.host;
    if (!width || !height) return;
    this.gl.setSize(width, height, false);
    this.frameArm();
    this.gl.render(this.scene, this.camera); // setSize empties the canvas: never show that
  }
  private frameArm() {
    if (!this.host) return;
    const { clientWidth: width, clientHeight: height } = this.host;
    if (!width || !height) return;
    const { x, y, zoom } = framing(width, height, this.covered);
    this.camera.aspect = width / height;
    this.camera.zoom = zoom;
    this.camera.setViewOffset(width, height, x, y, width, height); // also updates the projection
    this.draw();
  }

  private draw() {
    if (this.host && !this.planned) this.planned = requestAnimationFrame(this.frame);
  }
  private readonly frame = (now: number) => {
    this.planned = 0;
    if (!this.host) return;
    if (now - this.last < FRAME_MS) { this.draw(); return; }
    this.last = now;
    this.gl.render(this.scene, this.camera);
    if (this.quality.drawn(now)) this.applyQuality();
  };
}

/** Null when this browser has no WebGL or a model file is missing. */
export async function createRenderer(robot: RobotDescription, graphics: Graphics): Promise<StageRenderer | null> {
  if (!robot.model3d) return null;
  let gl: WebGLRenderer | null = null;
  try {
    const answer = await fetch(robot.model3d);
    if (!answer.ok) return null;
    const model = (await answer.json()).arms.follower as ArmModel;
    const { scene: parts } = await new GLTFLoader().loadAsync(new URL(model.model, new URL(robot.model3d, location.href)).href);
    parts.traverse((node) => { if ("geometry" in node) node.geometry = creased(node.geometry as Parameters<typeof creased>[0]); });
    gl = new WebGLRenderer({ antialias: true });
    return new StageRenderer(gl, robot, model, parts, graphics);
  } catch (error) {
    gl?.dispose();
    console.info("3D view unavailable:", error);
    return null;
  }
}
