import {
  BufferGeometry, ConeGeometry, DoubleSide, Float32BufferAttribute, Group, Line, LineBasicMaterial, Mesh, MeshBasicMaterial, Plane, RingGeometry, SphereGeometry, Vector3, type Raycaster,
} from "three";

/** A lamp of the scene that is edited, in metres in the frame of the arm. */
export interface LampMark { from: [number, number, number]; to: [number, number, number]; color: string; enabled: boolean }
/** What a person takes hold of: its head, its foot on the table, or the point it shines at. */
export type Grip = "head" | "foot" | "aim";

const MARK = 0xff7a2f;
const QUIET = 0x7d8694;
const LIFT = 0.0016;
const DOT = 0.011;
const HEAD = 0.034; // what is taken may be larger than what is seen
const UP = new Vector3(0, 0, 1);

const line = () => new Line(new BufferGeometry().setAttribute("position", new Float32BufferAttribute(6, 3)), new LineBasicMaterial({ transparent: true }));
function between(target: Line, a: Vector3, b: Vector3) {
  const places = target.geometry.getAttribute("position");
  places.setXYZ(0, ...a.toArray()); places.setXYZ(1, ...b.toArray());
  places.needsUpdate = true;
  target.geometry.computeBoundingSphere();
}

class Drawn {
  readonly root = new Group();
  readonly head = new Vector3();
  readonly aim = new Vector3();
  readonly hold = new Mesh(new SphereGeometry(HEAD, 12, 8), new MeshBasicMaterial());
  private readonly lamp = new Group();
  private readonly bulb = new Mesh(new SphereGeometry(0.014, 20, 14), new MeshBasicMaterial());
  private readonly shade = new Mesh(new ConeGeometry(0.028, 0.034, 28, 1, true), new MeshBasicMaterial({ side: DoubleSide }));
  private readonly foot = new Mesh(new RingGeometry(0.012, 0.019, 32), new MeshBasicMaterial({ side: DoubleSide, transparent: true, depthWrite: false }));
  private readonly point = new Mesh(new SphereGeometry(0.008, 20, 14), new MeshBasicMaterial({ color: MARK, transparent: true, depthTest: false })); // seen through what stands there
  private readonly pole = line();
  private readonly beam = line();

  constructor() {
    this.shade.rotation.x = Math.PI / 2; // its tip away from what it shines at
    this.shade.position.z = 0.012;
    this.hold.visible = false; // only to be found
    this.point.renderOrder = 2;
    this.lamp.add(this.bulb, this.shade, this.hold);
    this.root.add(this.lamp, this.foot, this.point, this.pole, this.beam);
  }
  show({ from, to, color, enabled }: LampMark, chosen: boolean, name: string) {
    this.root.name = name;
    this.head.set(...from); this.aim.set(...to);
    this.lamp.position.copy(this.head);
    this.lamp.quaternion.setFromUnitVectors(UP, this.head.clone().sub(this.aim).normalize());
    this.bulb.material.color.set(enabled ? color : 0x30333a);
    for (const { material } of [this.shade, this.foot, this.pole]) material.color.setHex(chosen ? MARK : QUIET);
    this.beam.material.color.setHex(MARK);
    this.pole.material.opacity = this.foot.material.opacity = chosen ? 1 : 0.7;
    this.beam.material.opacity = enabled ? 0.8 : 0.25;
    this.foot.position.set(from[0], from[1], LIFT);
    this.point.position.copy(this.aim);
    between(this.pole, this.head, this.foot.position);
    between(this.beam, this.head, this.aim);
    this.point.visible = this.beam.visible = chosen;
  }
  dispose() {
    this.root.removeFromParent();
    this.root.traverse((node) => { if (node instanceof Mesh || node instanceof Line) { node.geometry.dispose(); node.material.dispose(); } });
  }
}

/** The lamps as things that one can take hold of; only the editor shows them. */
export class Lamps {
  private drawn: Drawn[] = [];
  private chosen: number | null = null;

  constructor(private readonly root: Group) {}
  show(lamps: LampMark[], chosen: number | null) {
    this.chosen = chosen;
    while (this.drawn.length > lamps.length) this.drawn.pop()!.dispose();
    while (this.drawn.length < lamps.length) { const one = new Drawn(); this.drawn.push(one); this.root.add(one.root); }
    lamps.forEach((lamp, n) => this.drawn[n]!.show(lamp, n === chosen, `lamp-${n}`));
  }
  at(index: number) { return this.drawn[index]!; }
  /** What is under the pointer. `table`: the point of the table there, `size`: how near is enough. */
  find(ray: Raycaster, table: Vector3 | null, size: number): { index: number; grip: Grip } | null {
    const chosen = this.chosen === null ? undefined : this.drawn[this.chosen];
    // The dot and the ring can be in the same place: the middle is the dot then.
    const aim = chosen?.root.localToWorld(chosen.aim.clone());
    const there = aim && ray.ray.intersectPlane(new Plane(new Vector3(0, 1, 0), -aim.y), new Vector3());
    const dot = there ? there.distanceTo(aim) : Infinity;
    const first = ray.intersectObjects(this.drawn.map(({ hold }) => hold), false)[0];
    if (first) return { index: this.drawn.findIndex(({ hold }) => hold === first.object), grip: "head" };
    if (dot < DOT) return { index: this.chosen!, grip: "aim" };
    const near = ({ head }: Drawn) => table !== null && Math.hypot(table.x - head.x, table.y - head.y) < size;
    const index = chosen && near(chosen) ? this.chosen! : this.drawn.findIndex(near);
    if (index === this.chosen && index >= 0) return { index, grip: "foot" };
    if (dot < size) return { index: this.chosen!, grip: "aim" };
    return index < 0 ? null : { index, grip: "foot" };
  }
  dispose() { this.show([], null); }
}
