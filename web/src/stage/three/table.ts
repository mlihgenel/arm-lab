import {
  BoxHelper, BoxGeometry, BufferAttribute, BufferGeometry, CircleGeometry, Color, DoubleSide, Group, InstancedMesh, Matrix4, Mesh, MeshBasicMaterial, MeshStandardMaterial, RepeatWrapping, RingGeometry,
  CylinderGeometry, PlaneGeometry, SphereGeometry, SRGBColorSpace, TextureLoader, type Object3D, type Texture, type Vector3,
} from "three";
import { mergeGeometries } from "three/addons/utils/BufferGeometryUtils.js";
import { RoundedBoxGeometry } from "three/addons/geometries/RoundedBoxGeometry.js";
import type { TryMark } from "../../state/lastTest";
import type { Geom, Scene3d } from "../../state/scene3d";
import { creased } from "./arm";
import { LOOKS, type Theme } from "./look";

/** Where each object is, by name: x y z in metres and the turn as w x y z. */
export type Places = Record<string, number[]>;

const DARK_TABLE = new Color(0.25, 0.262, 0.29); // what the dark look leaves of its colour
const ROUNDING = 0.07; // of the shortest side
const MARK = 0xff7a2f;
const MARK_LIFT = 0.0015;
const TRY_LIFT = 0.002;
const TRIES = { worked: 0x1f9d63, missed: 0xd6401a }; // each has its own form too

function geometry(geom: Geom, loose: boolean): BufferGeometry {
  if (geom.shape === "box") {
    const { size } = geom;
    return loose ? new RoundedBoxGeometry(...size, 3, Math.min(...size) * ROUNDING) : new BoxGeometry(...size);
  }
  if (geom.shape === "cylinder") return new CylinderGeometry(geom.width / 2, geom.width / 2, geom.height, 48).rotateX(Math.PI / 2); // z is up
  if (geom.shape === "sphere") return new SphereGeometry(geom.width / 2, 40, 24);
  const made = new BufferGeometry();
  made.setAttribute("position", new BufferAttribute(new Float32Array(geom.vertices), 3));
  made.setIndex(geom.faces);
  return creased(made);
}
const place = (node: Object3D, [x, y, z]: number[], [w, i, j, k]: number[]) => {
  node.position.set(x!, y!, z!);
  node.quaternion.set(i!, j!, k!, w!);
};

const dropped = (root: Object3D) => root.traverse((node) => {
  if (!(node instanceof Mesh)) return;
  if (node instanceof InstancedMesh) node.dispose();
  node.geometry.dispose();
  for (const material of [node.material].flat()) material.dispose();
});

/** The simulated table and what is on it, in the frame of the arm. */
export class Table {
  readonly root = new Group();
  private readonly made = new Map<string, { key: string; group: Group }>();
  private readonly bodies = new Map<string, Group>();
  private readonly last = new Map<string, string>();
  private readonly surfaces: { id: string; material: MeshStandardMaterial; color: string }[] = [];
  private theme: Theme = "light";
  private gone = false;
  private readonly coming: Promise<void>[] = []; // pictures of surfaces
  // The sides of the table are not shaded: a dark band there would run behind the panels.
  private readonly side = new MeshBasicMaterial({ color: LOOKS.light.bg });
  // The table is seen from one side: this shows how high the gripper is, and over what.
  private readonly ring = new Mesh(new RingGeometry(0.013, 0.016, 40), new MeshBasicMaterial({ color: MARK, transparent: true, opacity: 0.75, side: DoubleSide, depthWrite: false }));
  private readonly drop = new Mesh(new CylinderGeometry(0.0006, 0.0006, 1, 6), new MeshBasicMaterial({ color: MARK, transparent: true, opacity: 0.45, depthWrite: false }));

  /** They help the person: a camera does not see them. */
  readonly marks = new Group();
  private readonly outlines: { helper: BoxHelper; timer?: ReturnType<typeof setTimeout> }[] = [];

  highlight(ids: string[]) {
    this.clearHighlight();
    for (const id of ids) {
      const group = this.made.get(id)?.group;
      if (!group) continue;
      const helper = new BoxHelper(group, MARK);
      helper.visible = group.visible;
      const entry: { helper: BoxHelper; timer?: ReturnType<typeof setTimeout> } = { helper };
      this.outlines.push(entry);
      this.marks.add(helper);
      if (helper.visible) this.startOutlineTimer(entry);
    }
  }

  private startOutlineTimer(entry: { helper: BoxHelper; timer?: ReturnType<typeof setTimeout> }) {
    if (entry.timer) return;
    entry.timer = setTimeout(() => {
      const at = this.outlines.indexOf(entry);
      if (at >= 0) this.outlines.splice(at, 1);
      entry.helper.removeFromParent();
      entry.helper.dispose();
      this.changed();
    }, 2000);
  }

  private clearHighlight() {
    for (const entry of this.outlines.splice(0)) {
      clearTimeout(entry.timer);
      entry.helper.removeFromParent();
      entry.helper.dispose();
    }
  }

  constructor(public scene: Scene3d, private readonly changed: () => void = () => {}, before?: Scene3d) {
    this.update(scene);
    this.drop.rotation.x = Math.PI / 2;
    this.ring.visible = this.drop.visible = false;
    this.marks.add(this.ring, this.drop);
    this.root.add(this.marks);
    if (before) {
      const old = new Map([...before.statics, ...before.bodies].map((one) => [one.id, JSON.stringify(one)]));
      const changed = [...scene.statics, ...scene.bodies].filter((one) => old.get(one.id) !== JSON.stringify(one)).map(({ id }) => id);
      if (JSON.stringify(before.light) !== JSON.stringify(scene.light) && !changed.includes("table")) changed.push("table");
      this.highlight(changed);
    }
  }

  /** Another version of the scene. What looks the same stays, with its picture. */
  update(scene: Scene3d) {
    const relit = !scene.light !== !this.scene.light;
    this.scene = scene;
    if (relit) this.setLook(this.theme);
    const ids = new Set([...scene.statics, ...scene.bodies].map(({ id }) => id));
    for (const id of this.made.keys()) if (!ids.has(id)) this.remove(id);
    for (const { id, pos, quat, geoms } of scene.statics) place(this.add(id, geoms, false), pos, quat);
    for (const { id, geoms } of scene.bodies) {
      const body = this.add(id, geoms, true);
      if (this.bodies.get(id) === body) continue;
      body.visible = false; // until its place is known
      this.bodies.set(id, body);
    }
  }
  private remove(id: string) {
    const { group } = this.made.get(id)!;
    for (let i = this.outlines.length - 1; i >= 0; i--) {
      if (this.outlines[i]!.helper.object !== group) continue;
      const [gone] = this.outlines.splice(i, 1);
      clearTimeout(gone!.timer);
      gone!.helper.removeFromParent();
      gone!.helper.dispose();
    }
    for (const table of this.surfaces.filter((one) => one.id === id)) { table.material.map?.dispose(); this.surfaces.splice(this.surfaces.indexOf(table), 1); }
    group.removeFromParent();
    dropped(group);
    this.made.delete(id);
    this.bodies.delete(id);
    this.last.delete(id);
  }

  private add(id: string, geoms: Geom[], loose: boolean): Group {
    const key = JSON.stringify([loose, geoms]);
    const there = this.made.get(id);
    if (there?.key === key) return there.group;
    if (there) this.remove(id);
    const group = new Group();
    group.name = id;
    for (const geom of geoms) {
      const material = new MeshStandardMaterial({ color: geom.color, roughness: id === "table" ? 0.85 : 0.55 });
      const surface = id === "table";
      if (surface) {
        const part = { id, material, color: geom.color };
        this.surfaces.push(part);
        if (geom.surface && geom.shape === "box") this.cover(part, geom.surface, geom.size);
      }
      const { side } = this;
      const mesh = new Mesh(geometry(geom, loose), surface ? [side, side, side, side, material, side] : material); // top: +z
      mesh.castShadow = !surface;
      mesh.receiveShadow = true;
      place(mesh, geom.pos, geom.quat);
      group.add(mesh);
    }
    this.root.add(group);
    this.made.set(id, { key, group });
    if (id === "table") this.setLook(this.theme);
    return group;
  }

  /** The picture is as wide as a metre. It comes later: until then there is only the colour. */
  private cover(part: { material: MeshStandardMaterial; color: string }, name: string, [width, depth]: number[]) {
    let arrived = () => {};
    this.coming.push(new Promise((done) => { arrived = done; }));
    new TextureLoader().load(`/static/assets/table/${encodeURIComponent(name)}.png`, (texture: Texture) => {
      arrived();
      if (this.gone || !this.surfaces.some((one) => one.material === part.material)) { texture.dispose(); return; }
      texture.wrapS = texture.wrapT = RepeatWrapping;
      texture.repeat.set(width!, depth!);
      texture.colorSpace = SRGBColorSpace;
      texture.anisotropy = 8; // the table is seen from the side
      part.material.map = texture;
      part.material.needsUpdate = true;
      part.color = "#ffffff"; // the picture has the colour
      this.setLook(this.theme);
      this.changed();
    }, undefined, arrived); // without the picture the colour stays
  }
  /** Nothing is missing any more. */
  async whole() { await Promise.all(this.coming); }

  /** True when something moved. An object that is not told is not shown. */
  move(places: Places | undefined): boolean {
    let moved = false;
    for (const [id, body] of this.bodies) {
      const told = places?.[id];
      const key = told?.join() ?? "";
      if (key === (this.last.get(id) ?? "")) continue;
      this.last.set(id, key);
      body.visible = told !== undefined;
      if (told) place(body, told.slice(0, 3), told.slice(3));
      moved = true;
    }
    if (moved) {
      for (const entry of this.outlines) {
        const was = entry.helper.visible;
        entry.helper.visible = entry.helper.object.visible;
        if (!was && entry.helper.visible) this.startOutlineTimer(entry);
        entry.helper.update();
      }
    }
    return moved;
  }

  /** Marks the point of the table below the tip of the gripper; null: no mark. */
  mark(tip: Vector3 | null) {
    const height = tip ? tip.z - MARK_LIFT : 0;
    this.ring.visible = tip !== null;
    this.drop.visible = height > 0.004;
    if (!tip) return;
    this.ring.position.set(tip.x, tip.y, MARK_LIFT);
    this.drop.position.set(tip.x, tip.y, MARK_LIFT + height / 2);
    this.drop.scale.y = Math.max(height, 0.001);
  }

  /** Where the object lay in each try of a test, and whether it worked. */
  setTries(tries: TryMark[]) {
    for (const [name, color] of Object.entries(TRIES)) {
      const old = this.marks.getObjectByName(name);
      if (old) { old.removeFromParent(); dropped(old); }
      const places = tries.filter(({ worked }) => worked === (name === "worked"));
      if (!places.length) continue;
      const stroke = () => new PlaneGeometry(0.0145, 0.0032);
      const form = name === "worked" ? new CircleGeometry(0.0055, 24) : mergeGeometries([stroke().rotateZ(Math.PI / 4), stroke().rotateZ(-Math.PI / 4)]);
      const mesh = new InstancedMesh(form, new MeshBasicMaterial({ color, transparent: true, opacity: 0.9, depthWrite: false }), places.length);
      mesh.name = name;
      places.forEach(({ at: [x, y] }, i) => mesh.setMatrixAt(i, new Matrix4().makeTranslation(x, y, TRY_LIFT)));
      this.marks.add(mesh);
    }
  }

  /** In the dark look the table gets darker too, unless the scene brings its own light. */
  setLook(theme: Theme) {
    this.theme = theme;
    this.side.color.setHex(LOOKS[theme].bg);
    for (const { material, color } of this.surfaces) {
      material.color = new Color(color);
      if (theme === "dark" && !this.scene.light) material.color.convertLinearToSRGB().multiply(DARK_TABLE).convertSRGBToLinear();
    }
  }

  dispose() {
    this.clearHighlight();
    this.gone = true;
    for (const { material } of this.surfaces) material.map?.dispose();
    this.root.removeFromParent();
    dropped(this.root);
  }
}
