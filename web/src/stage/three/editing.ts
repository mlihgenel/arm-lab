import {
  BoxHelper, BufferGeometry, Color, DoubleSide, Float32BufferAttribute, Group, LineBasicMaterial, LineLoop, Mesh, MeshBasicMaterial, Plane, PlaneGeometry,
  Raycaster, RingGeometry, SphereGeometry, Vector2, Vector3, type Camera, type Object3D,
} from "three";
import type { OrbitControls } from "three/addons/controls/OrbitControls.js";
import type { Scene3d } from "../../state/scene3d";
import { Lamps, type Grip, type LampMark } from "./lamps";
import type { Places, Table } from "./table";

export type Corner = [number, number];
/** A scene that is edited. Lengths are metres in the frame of the arm. */
export interface Draft3d {
  drawn: Scene3d; places: Places;
  selected: string | null; far: boolean; // hardly in reach
  area: { x: [number, number]; y: [number, number] } | null; // where the selected object may begin
  reach: { x: number; near: number; far: number };
  lamps: LampMark[]; lamp: number | null; // the one that was chosen
}
/** What the person does. `drag` gives where the middle of the thing should be, `hang` where the lamp
 *  should be and `aim` what it should shine at. */
export interface Hands {
  pick(id: string | null): void; drag(id: string, x: number, y: number): void; stretch(corner: Corner, x: number, y: number): void; drop(): void;
  lamp(index: number): void; hang(index: number, x: number, y: number, z: number): void; aim(index: number, x: number, y: number): void;
}

const MARK = 0xff7a2f;
const FAR = 0xe0b341;
const LIFT = 0.0012;
const CORNERS: Corner[] = [[-1, -1], [1, -1], [1, 1], [-1, 1]];
const SIDE = (100 * Math.PI) / 180; // the arm turns this far to each side
const STILL_PX = 4; // less is a click
const ABOVE = 0.8; // looking down so steeply, a lamp moves over the table and not up

const flat = (opacity: number, color = MARK) => new MeshBasicMaterial({ color, transparent: true, opacity, side: DoubleSide, depthWrite: false });

/** Picks and pulls what is on the table, and draws what only the editor shows. */
export class Editing {
  private readonly marks = new Group();
  private readonly fill = new Mesh(new PlaneGeometry(1, 1), flat(0.2));
  private readonly edge = new LineLoop(new BufferGeometry(), new LineBasicMaterial({ color: MARK }));
  private readonly handles = CORNERS.map(() => new Mesh(new SphereGeometry(0.007, 20, 14), new MeshBasicMaterial({ color: MARK })));
  private readonly ray = new Raycaster();
  private readonly table = new Plane(new Vector3(0, 1, 0), 0);
  private readonly lamps = new Lamps(this.marks);
  private outline: BoxHelper | null = null;
  private reach: Mesh[] = [];
  private things = new Map<Object3D, string>();
  private draft: Draft3d | null = null;
  private held: { move: (at: Vector3) => void; plane: Plane; from: Vector2; moved: boolean; pointer: number } | null = null;
  private empty: Vector2 | null = null; // where the empty table was pressed
  private readonly stop = new AbortController();

  constructor(private readonly hands: Hands, private readonly camera: Camera, private readonly controls: OrbitControls, private readonly world: Group, private readonly draw: () => void) {
    this.edge.geometry.setAttribute("position", new Float32BufferAttribute(CORNERS.flatMap(([x, y]) => [x / 2, y / 2, 0]), 3));
    this.marks.add(this.fill, this.edge, ...this.handles);
    world.add(this.marks);
    const { signal } = this.stop;
    const { canvas } = this;
    // Before the view hears of it: it turns only when nothing was picked.
    canvas.addEventListener("pointerdown", this.down, { capture: true, signal });
    canvas.addEventListener("pointermove", this.move, { signal });
    for (const end of ["pointerup", "pointercancel"] as const) canvas.addEventListener(end, this.up, { signal });
  }

  /** The points of the chosen lamp that a person takes hold of, on the stage. */
  get grips(): Vector3[] {
    const lamp = this.draft && this.draft.lamp !== null ? this.draft.lamps[this.draft.lamp] : undefined;
    if (!lamp) return [];
    this.world.updateWorldMatrix(true, false);
    return [lamp.from, [lamp.from[0], lamp.from[1], 0] as const, lamp.to].map((at) => this.world.localToWorld(new Vector3(...at)));
  }
  /** True when another lamp was chosen, and not in the view: it may be outside of it. */
  show(draft: Draft3d, table: Table): boolean {
    const chosen = draft.lamp !== null && draft.lamp !== this.draft?.lamp && !this.held;
    this.draft = draft;
    this.things = new Map(draft.drawn.bodies.flatMap(({ id }) => { const node = table.root.getObjectByName(id); return node ? [[node, id]] : []; }));
    const { area } = draft;
    for (const mark of [this.fill, this.edge, ...this.handles]) mark.visible = area !== null;
    if (area) {
      const middle = [(area.x[0] + area.x[1]) / 2, (area.y[0] + area.y[1]) / 2] as const;
      const size = [Math.max(area.x[1] - area.x[0], 0.001), Math.max(area.y[1] - area.y[0], 0.001)] as const;
      for (const mark of [this.fill, this.edge]) { mark.position.set(...middle, LIFT); mark.scale.set(...size, 1); }
      CORNERS.forEach(([x, y], n) => this.handles[n]!.position.set(middle[0] + (x * size[0]) / 2, middle[1] + (y * size[1]) / 2, LIFT));
    }
    this.lamps.show(draft.lamps, draft.lamp);
    this.drawReach(draft.reach);
    this.drawOutline(draft);
    return chosen;
  }
  private drawReach({ x, near, far }: Draft3d["reach"]) {
    if (this.reach.length) return;
    this.reach = [[near, far, 0.07], [far - 0.0015, far, 0.6]].map(([inner, outer, opacity]) => new Mesh(new RingGeometry(inner, outer, 96, 1, -SIDE, 2 * SIDE), flat(opacity!, 0x7d8694)));
    for (const ring of this.reach) { ring.position.set(x, 0, LIFT / 2); this.marks.add(ring); }
  }
  private drawOutline({ selected, far }: Draft3d) {
    const node = [...this.things].find(([, id]) => id === selected)?.[0];
    this.outline?.removeFromParent();
    this.outline?.dispose();
    this.outline = null;
    if (!node) return;
    node.updateWorldMatrix(true, true);
    this.outline = new BoxHelper(node, new Color(far ? FAR : MARK));
    this.world.parent!.add(this.outline); // its lines are in the frame of the whole stage
  }

  private get canvas() { return this.controls.domElement as HTMLCanvasElement; }
  private aim(event: PointerEvent) {
    const { left, top, width, height } = this.canvas.getBoundingClientRect();
    this.ray.setFromCamera(new Vector2(((event.clientX - left) / width) * 2 - 1, 1 - ((event.clientY - top) / height) * 2), this.camera);
  }
  /** The point of the table, or of another plane, under the pointer. */
  private point(plane = this.table): Vector3 | null {
    const at = this.ray.ray.intersectPlane(plane, new Vector3());
    return at && this.world.worldToLocal(at);
  }
  /** All that is as high above the table as this. */
  private level(place: Vector3) { return new Plane().setFromNormalAndCoplanarPoint(new Vector3(0, 1, 0), this.world.localToWorld(place.clone())); }
  /** Where a lamp goes when it is pulled there: up, down and sideways as one sees it. */
  private facing(place: Vector3): Plane {
    const way = this.camera.getWorldDirection(new Vector3());
    const normal = Math.abs(way.y) > ABOVE ? new Vector3(0, 1, 0) : way.setY(0).normalize();
    return new Plane().setFromNormalAndCoplanarPoint(normal, this.world.localToWorld(place.clone()));
  }
  private lampAt(event: PointerEvent) {
    const lamp = this.lamps.find(this.ray, this.point(), event.pointerType === "touch" ? 0.03 : 0.02);
    return lamp?.grip === "foot" && lamp.index !== this.draft?.lamp && this.hit() ? null : lamp; // what stands on its ring comes first
  }
  private pull(index: number, grip: Grip): Pick<NonNullable<Editing["held"]>, "move" | "plane"> {
    const { head, aim } = this.lamps.at(index);
    const place = head.clone();
    if (grip === "aim") return { plane: this.level(aim), move: (to) => this.hands.aim(index, to.x, to.y) };
    if (grip === "foot") return { plane: this.table, move: (to) => this.hands.hang(index, to.x, to.y, place.z) };
    const plane = this.facing(place);
    const off = place.clone().sub(this.point(plane) ?? place); // it does not jump under the pointer
    return { plane, move: (to) => { const { x, y, z } = to.add(off); this.hands.hang(index, x, y, z); } };
  }
  private hit(): string | null {
    this.world.updateWorldMatrix(true, true); // where things are now, not when they were last drawn
    const first = this.ray.intersectObjects([...this.things.keys()], true)[0];
    for (let node: Object3D | null = first?.object ?? null; node; node = node.parent) if (this.things.has(node)) return this.things.get(node)!;
    return null;
  }

  private readonly down = (event: PointerEvent) => {
    if (this.held || !this.draft) { event.stopImmediatePropagation(); return; } // a second finger
    this.empty = null;
    if (event.button !== 0 || event.shiftKey) return;
    this.aim(event);
    this.world.updateWorldMatrix(true, true);
    const lamp = this.lampAt(event);
    if (lamp) {
      this.take(event, this.pull(lamp.index, lamp.grip));
      this.hands.lamp(lamp.index);
      return;
    }
    const at = this.point();
    if (!at) return;
    const size = event.pointerType === "touch" ? 0.025 : 0.014;
    const corner = this.draft.area ? this.handles.findIndex(({ position }) => position.distanceTo(at) < size) : -1;
    const id = corner < 0 ? this.hit() : null;
    if (corner < 0 && id === null) { this.empty = new Vector2(event.clientX, event.clientY); return; }
    let move: (to: Vector3) => void;
    if (id === null) move = (to) => this.hands.stretch(CORNERS[corner]!, to.x, to.y);
    else {
      const [x, y] = this.draft.places[id]!;
      const [dx, dy] = [x! - at.x, y! - at.y]; // it does not jump under the pointer
      move = (to) => this.hands.drag(id, to.x + dx, to.y + dy);
      this.hands.pick(id);
    }
    this.take(event, { move, plane: this.table });
  };
  private take(event: PointerEvent, how: Pick<NonNullable<Editing["held"]>, "move" | "plane">) {
    event.stopImmediatePropagation();
    event.preventDefault();
    const { canvas } = this;
    canvas.parentElement?.focus({ preventScroll: true });
    canvas.setPointerCapture(event.pointerId);
    this.held = { ...how, from: new Vector2(event.clientX, event.clientY), moved: false, pointer: event.pointerId };
  }
  private readonly move = (event: PointerEvent) => {
    const { held } = this;
    if (!held) { this.hover(event); return; }
    if (event.pointerId !== held.pointer) return;
    if (!held.moved && held.from.distanceTo(new Vector2(event.clientX, event.clientY)) < STILL_PX) return;
    held.moved = true;
    this.aim(event);
    const at = this.point(held.plane);
    if (at) held.move(at);
  };
  private readonly up = (event: PointerEvent) => {
    if (this.held?.pointer === event.pointerId) {
      this.held = null;
      this.hands.drop();
    } else if (this.empty && event.type === "pointerup" && this.empty.distanceTo(new Vector2(event.clientX, event.clientY)) < STILL_PX) this.hands.pick(null);
    this.empty = null;
  };
  private hover(event: PointerEvent) {
    if (event.buttons || event.pointerType === "touch") return;
    this.aim(event);
    const at = this.point();
    const corner = at && this.draft?.area && this.handles.some(({ position }) => position.distanceTo(at) < 0.014);
    this.canvas.style.cursor = corner ? "nwse-resize" : this.lampAt(event) || this.hit() ? "move" : "grab";
  }

  dispose() {
    this.stop.abort();
    this.canvas.style.cursor = "grab";
    this.outline?.removeFromParent();
    this.outline?.dispose();
    this.lamps.dispose();
    this.marks.removeFromParent();
    this.marks.traverse((node) => {
      if (node instanceof Mesh || node instanceof LineLoop) { node.geometry.dispose(); node.material.dispose(); }
    });
    this.draw();
  }
}
