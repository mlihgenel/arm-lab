import { ACESFilmicToneMapping, Group, PCFShadowMap, PerspectiveCamera, Scene, Spherical, Vector3, type Object3D, type WebGLRenderer } from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import type { Joints } from "../../api/live";
import type { RobotDescription } from "../../api/types.gen";
import { NOTHING_COVERED, type SafeArea } from "../../shell/safeArea";
import { Editing, type Draft3d, type Hands } from "./editing";
import { Arm, type ArmModel } from "./arm";
import { Look, type Theme } from "./look";
import { Player, type MotionName } from "./motions";
import { LEVELS, Quality, type Graphics } from "./quality";
import type { TryMark } from "../../state/lastTest";
import type { Scene3d, SceneCamera } from "../../state/scene3d";
import { filmed, fit, shoot, type Film } from "./filming";
import { Table, type Places } from "./table";
import { framing, goBack } from "./view";

const FRAME_MS = 1000 / 30 - 3; // at most 30 pictures a second; screens are not exactly on time
// Camera positions around the point looked at; the arm reaches about 0.4 m up and forward.
const VIEWS = { home: [0.57, 0.34, 0.7], front: [1, 0.12, 0.02], side: [0.02, 0.12, 1], behind: [-0.72, 0.6, 0.3], top: [-0.001, 1.1, 0] } as const;
export type ViewName = keyof typeof VIEWS;
const TARGET = new Vector3(0.12, 0.15, 0);
const PICTURE = { width: 720, height: 360, from: [0.93, 0.64, 0.32], at: [0.25, 0.02, 0] } as const; // of a scene, on its card
// Home: the arm large and from the side.
const FOV = 32;
const WELCOME = { fov: 16.5, from: [0.8, 0.37, 0.95], at: [0.19, 0.137, 0] } as const;
const TURN_RAD = 0.12;
const [FARTHEST_M, WITH_LAMPS_M] = [2, 3]; // from what one looks at
const FAR_M = 0.4; // the view slides at most this far from the arm
const THIN_RAD = 0.6; // from straight above
const SLIDE = 0.05; // of the distance, for one key press
const SLIDES: Record<string, [right: number, up: number]> = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, 1], ArrowDown: [0, -1] };
const KEYS: Record<string, [turn: number, tilt: number, zoom: number]> = {
  ArrowLeft: [-TURN_RAD, 0, 1], ArrowRight: [TURN_RAD, 0, 1], ArrowUp: [0, -TURN_RAD, 1], ArrowDown: [0, TURN_RAD, 1],
  "+": [0, 0, 0.88], "=": [0, 0, 0.88], "-": [0, 0, 1.14],
};

/** The 3D view: the follower solid, the pose the leader asks for see-through. There is one for the
 * whole page. Its canvas moves to where it is shown, so WebGL starts only once. It draws only when
 * something changed. */
export class StageRenderer {
  private readonly scene = new Scene();
  private readonly camera = new PerspectiveCamera(FOV, 1, 0.01, 20);
  private readonly controls: OrbitControls;
  private readonly look: Look;
  private readonly follower: Arm;
  private readonly leader: Arm;
  private readonly sizes = new ResizeObserver(() => this.resize());
  private quality: Quality;
  private sharpness = 1; // pixels that a picture gets for one of the page
  private host: HTMLElement | null = null;
  private covered: SafeArea = NOTHING_COVERED;
  private theme: Theme = "light";
  private planned = 0;
  private last = 0;
  private asked = 0; // when the picture that comes next was asked for
  private live = false;
  private objects: Joints["objects"]; // where they were last told to be: only changes are told
  private leaderKnown = false;
  private known: Joints["follower"] = {};
  private chosen: { from: Vector3; at: Vector3 } | null = null; // the view to go back to after Home
  private readonly player = new Player();
  private free = false;
  private table: Table | null = null; private tries: TryMark[] = [];
  private editing: Editing | null = null;
  private readonly world = new Group();
  private readonly films = new Set<Film>();
  private ratio = 1; // pixels of the canvas for one of the page

  constructor(private readonly gl: WebGLRenderer, private readonly robot: RobotDescription, model: ArmModel, parts: Object3D, graphics: Graphics, private readonly software = false) {
    gl.shadowMap.enabled = true;
    gl.shadowMap.type = PCFShadowMap;
    gl.toneMapping = ACESFilmicToneMapping;
    this.look = new Look(gl, this.scene);
    const { print, motor, ghost } = this.look;
    this.leader = new Arm(model, parts.clone(true), { print: ghost, motor: ghost }, false);
    this.follower = new Arm(model, parts, { print, motor }, true);
    this.leader.root.visible = false;
    const { world } = this;
    world.rotation.x = -Math.PI / 2; // the URDF is Z-up
    world.add(this.follower.root, this.leader.root);
    this.scene.add(world);
    this.controls = new OrbitControls(this.camera, gl.domElement);
    Object.assign(this.controls, { enableDamping: false, maxTargetRadius: FAR_M, cursorStyle: "grab", minDistance: 0.25, maxDistance: FARTHEST_M, maxPolarAngle: Math.PI / 2 - 0.02 });
    this.controls.cursor.copy(TARGET); // what maxTargetRadius is measured from
    this.controls.addEventListener("change", () => { this.stayAbove(); this.uncover(); this.draw(); });
    this.quality = new Quality(graphics, software);
    this.look.rich = this.quality.rich;
    this.applyQuality();
    this.setView("home");
    gl.domElement.addEventListener("dblclick", () => { if (this.chosen) this.viewHome(); else this.setView("home"); });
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

  setJoints({ follower, leader, objects }: Joints) {
    if (!Object.keys(this.known = follower).length) this.follower.straighten();
    const moved = this.poseFollower();
    const target = this.leader.pose(this.robot.joints, leader);
    this.leaderKnown = Object.keys(leader).length > 0;
    this.objects = objects;
    const carried = this.placeObjects(moved);
    if (this.placeLeader() || moved || carried || (target && this.live)) this.draw();
  }
  /** On Home an arm that is known to be free of a connection plays; everywhere else it is where it was last. */
  private get plays() { return this.chosen !== null && this.free && this.robot.joints.length === this.player.pose.length; }
  private poseFollower(): boolean {
    const { joints } = this.robot;
    return this.follower.pose(joints, this.plays ? Object.fromEntries(joints.map(({ name }, i) => [name, this.player.pose[i]!])) : this.known);
  }
  private viewHome() {
    this.controls.target.set(...WELCOME.at);
    this.camera.position.set(...WELCOME.from);
    this.controls.update(); // draws
  }
  /** Home shows the arm larger, on a plain floor. It can be turned there; the wheel belongs to the page. */
  welcome(on: boolean) {
    if (on === (this.chosen !== null)) return;
    const { camera, controls, chosen } = this;
    this.chosen = on ? { from: camera.position.clone(), at: controls.target.clone() } : null;
    controls.enableZoom = controls.enablePan = !on;
    camera.fov = on ? WELCOME.fov : FOV;
    camera.updateProjectionMatrix();
    this.look.setPlain(on);
    this.player.reset(); this.free = false; // until the page says so
    if (on) this.viewHome();
    else {
      controls.target.copy(chosen!.at);
      camera.position.copy(chosen!.from);
      controls.update();
      this.follower.straighten(); // what is not known does not keep the greeting
    }
    this.poseFollower();
    this.draw();
  }
  /** `free`: no arm is connected, so the drawn one may move by itself. `idle`: it also does so unasked. */
  setPlay(free: boolean, idle: boolean) {
    if (free && !this.free) this.player.reset();
    if (!free) this.follower.straighten(); // until the real pose is known
    this.free = free;
    this.player.idle = idle;
    this.poseFollower();
    this.draw();
  }
  play(name: MotionName) { this.player.play(name); this.draw(); }
  /** The joint that a person moves now is orange. */
  markJoint(name: string | null) { if (this.follower.mark(name, this.look.marked)) this.draw(); }
  /** True when an object moved. `reached`: the gripper is somewhere else, and so is its mark. */
  private placeObjects(reached: boolean): boolean {
    if (!this.table) return false;
    const objects = this.live ? this.objects : undefined;
    const carried = this.table.move(objects);
    if (carried || reached) this.table.mark(objects ? this.follower.tip(this.robot.joints) : null);
    return carried;
  }

  setTries(tries: TryMark[]) { this.tries = tries; this.table?.setTries(tries); this.draw(); }
  /** The simulated table around the arm; null for a real one. */
  setTable(scene: Scene3d | null, highlight = false) {
    if (this.table?.scene === scene || (!this.table && !scene)) return;
    const before = highlight ? this.table?.scene : undefined; this.table?.dispose();
    this.table = scene && new Table(scene, () => this.draw(), before);
    if (this.table) { this.table.setLook(this.theme); this.table.setTries(this.tries); this.world.add(this.table.root); }
    this.look.setTable(scene !== null);
    this.look.setLight(scene?.light ?? null);
    this.placeObjects(true);
    this.draw();
  }
  /** Shows on `canvas` what a camera of the scene sees, until the answer is called. `size` is that
   *  of the recorded picture: it has the same shape. */
  film(canvas: HTMLCanvasElement, seen: SceneCamera, size: [number, number]): () => void {
    const holder = (seen.on === "gripper" ? this.follower.held(this.robot.joints) : null) ?? this.world;
    const film = filmed(canvas, seen, size, holder);
    this.films.add(film);
    this.sizes.observe(canvas);
    this.resize();
    return () => {
      this.sizes.unobserve(canvas);
      film.camera.removeFromParent();
      this.films.delete(film);
      this.resize();
    };
  }
  /** The scene editor takes the view over: what lies on the table can be picked and pulled. The arm
   *  stands still meanwhile. Null: back to the arm. */
  edit(hands: Hands | null) {
    this.editing?.dispose();
    this.editing = hands && new Editing(hands, this.camera, this.controls, this.world, () => this.draw());
    this.controls.maxDistance = hands ? WITH_LAMPS_M : FARTHEST_M;
    this.controls.update();
    this.setTable(null);
    if (hands) this.setLive(false);
    this.uncover();
  }
  /** Seen from above the arm hides the table: in the editor one looks through it then. */
  private uncover() {
    this.look.thin(this.editing !== null && this.controls.getPolarAngle() < THIN_RAD);
    this.look.clear(this.editing ? this.controls.getDistance() : 0);
  }
  /** A still picture of a scene, without the arm. Null while the view is shown: there is one canvas. */
  async picture(drawn: Scene3d, places: Places): Promise<string | null> {
    const table = new Table(drawn);
    await table.whole();
    if (this.host || this.films.size) { table.dispose(); return null; }
    const others = [this.follower.root, this.leader.root, ...(this.table ? [this.table.root] : [])].filter(({ visible }) => visible);
    try {
      table.setLook(this.theme);
      table.move(places);
      for (const other of others) other.visible = false;
      this.world.add(table.root);
      this.look.setTable(true);
      this.look.setLight(drawn.light ?? null);
      const camera = new PerspectiveCamera(30, PICTURE.width / PICTURE.height, 0.01, 20);
      camera.position.fromArray(PICTURE.from);
      camera.lookAt(...PICTURE.at);
      this.gl.setPixelRatio(1);
      this.gl.setSize(PICTURE.width, PICTURE.height, false);
      this.gl.render(this.scene, camera);
      return this.gl.domElement.toDataURL("image/jpeg", 0.88); // at once: the canvas forgets it
    } finally {
      table.dispose();
      for (const other of others) other.visible = true;
      this.look.setTable(this.table !== null);
      this.look.setLight(this.table?.scene.light ?? null);
      this.applyQuality();
    }
  }
  showDraft(draft: Draft3d) {
    if (!this.editing) return;
    if (this.table) this.table.update(draft.drawn); else this.setTable(draft.drawn);
    this.look.setLight(draft.drawn.light ?? null);
    this.table!.move(draft.places);
    if (this.editing.show(draft, this.table!)) this.seeLamp();
    this.draw();
  }
  /** A lamp hangs above what one usually looks at: go back until it can be taken. */
  private seeLamp() { if (this.editing && this.host) goBack(this.camera, this.controls, this.editing.grips, this.host, this.covered); }
  turnGripper(degrees: number) {
    const turned = this.follower.turnGripper(this.robot.joints, degrees);
    if (this.leader.turnGripper(this.robot.joints, degrees) || turned) this.draw();
  }
  /** Without a connection nobody knows where the leader and the objects are: they are not shown. */
  setLive(live: boolean) {
    this.live = live;
    const carried = this.placeObjects(true);
    if (this.placeLeader() || carried) this.draw();
  }
  private placeLeader() {
    const visible = this.live && this.leaderKnown;
    if (this.leader.root.visible === visible) return false;
    this.leader.root.visible = visible;
    return true;
  }

  setSafeArea(covered: SafeArea) { this.covered = covered; this.frameArm(); }
  setView(view: ViewName) {
    this.controls.target.copy(TARGET);
    this.camera.position.fromArray(VIEWS[view]).add(TARGET);
    this.controls.update();
    this.seeLamp();
    this.draw();
  }
  setLook(theme: Theme) { this.theme = theme; this.look.set(theme); this.table?.setLook(theme); this.draw(); }
  setGraphics(graphics: Graphics) {
    this.quality = new Quality(graphics, this.software);
    this.applyQuality();
    if (this.quality.rich !== this.look.rich) { this.look.rich = this.quality.rich; this.setLook(this.theme); }
  }

  /** The point looked at does not go below the table, so the camera does not either. */
  private stayAbove() {
    const { target } = this.controls;
    if (target.y >= 0) return;
    this.camera.position.y -= target.y;
    target.y = 0;
  }

  /** Which way along x or y of the table an arrow key pushes, as the person sees it. */
  push(key: string): [number, number] | null {
    const arrow = SLIDES[key];
    if (!arrow) return null;
    const { x, z } = new Vector3(1, 0, 0).applyQuaternion(this.camera.quaternion); // to the right; the arm's y is -z
    const right = Math.abs(x) > Math.abs(z) ? [Math.sign(x), 0] : [0, -Math.sign(z)];
    const [across, away] = arrow;
    return [across * right[0]! - away * right[1]! + 0, across * right[1]! + away * right[0]! + 0];
  }

  /** Arrow keys turn, with Shift they slide; +/− zoom. True when the key was one of them. */
  key(name: string, shift = false): boolean {
    const { target } = this.controls;
    const slide = shift && SLIDES[name];
    if (slide) {
      const far = this.camera.position.distanceTo(target) * SLIDE;
      const by = new Vector3(slide[0] * far, slide[1] * far, 0).applyQuaternion(this.camera.quaternion);
      const before = target.clone();
      target.add(by).sub(TARGET).clampLength(0, FAR_M).add(TARGET);
      this.camera.position.add(target.clone().sub(before));
      this.controls.update();
      this.stayAbove();
      this.draw();
      return true;
    }
    const step = KEYS[name];
    if (!step) return false;
    const around = new Spherical().setFromVector3(this.camera.position.clone().sub(target));
    around.theta += step[0];
    around.phi = Math.min(this.controls.maxPolarAngle, around.phi + step[1]);
    around.radius *= step[2];
    around.makeSafe();
    this.camera.position.setFromSpherical(around).add(target);
    this.controls.update(); // keeps the distance in its limits
    this.draw();
    return true;
  }

  private applyQuality() {
    const { shadow, pixelRatio } = LEVELS[this.quality.level];
    this.sharpness = Math.min(devicePixelRatio || 1, pixelRatio);
    this.look.shadows(shadow);
    this.resize();
  }
  /** The canvas has room for every picture that is drawn on it, also when the view itself is small. */
  private resize() {
    let [wide, high] = [0, 0];
    for (const film of this.films) {
      fit(film, this.sharpness);
      [wide, high] = [Math.max(wide, film.width), Math.max(high, film.height)];
    }
    const { clientWidth: width = 0, clientHeight: height = 0 } = this.host ?? {};
    if (width && height) {
      this.ratio = Math.max(this.sharpness, wide && (wide + 1) / width, high && (high + 1) / height);
      this.gl.setPixelRatio(this.ratio);
      this.gl.setSize(width, height, false);
      this.frameArm();
    } else if (wide && high) {
      this.gl.setPixelRatio(this.ratio = 1);
      this.gl.setSize(wide, high, false);
    } else return;
    this.render(); // setSize empties the canvas: never show that
  }
  private render() {
    const { gl, films, host } = this;
    try {
      if (films.size) this.shootFilms();
      if (!host) return;
      if (films.size) gl.setViewport(0, 0, host.clientWidth, host.clientHeight);
      gl.render(this.scene, this.camera);
    } finally { gl.shadowMap.autoUpdate = true; }
  }
  /** Without what only helps the person. */
  private shootFilms() {
    const { leader, table } = this;
    const ghost = leader.root.visible;
    leader.root.visible = false;
    if (table) table.marks.visible = false;
    try { shoot(this.gl, this.scene, this.films, this.ratio); } finally {
      leader.root.visible = ghost;
      if (table) table.marks.visible = true;
    }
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
    if ((!this.host && !this.films.size) || this.planned) return;
    this.asked = performance.now();
    this.planned = requestAnimationFrame(this.frame);
  }
  private readonly frame = (now: number) => {
    this.planned = 0;
    if (!this.host && !this.films.size) return;
    if (now - this.last < FRAME_MS) { this.planned = requestAnimationFrame(this.frame); return; }
    this.last = now;
    const goesOn = this.plays && this.player.step(now);
    if (this.plays) this.poseFollower();
    this.render();
    if (this.quality.drawn(now, this.asked)) this.applyQuality();
    if (goesOn) this.draw();
  };
}
