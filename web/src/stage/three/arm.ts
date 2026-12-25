import { BufferAttribute, Group, Mesh, Vector3, type BufferGeometry, type Material, type Object3D } from "three";
import type { RobotJoint } from "../../api/types.gen";
import { toRadians } from "./mapping";

interface Joint {
  name: string; type: string; parent: string; child: string;
  xyz: [number, number, number]; rpy: [number, number, number];
  axis?: [number, number, number]; lower?: number; upper?: number;
}
export interface ArmModel { model: string; root: string; joints: Joint[] }
interface Turning { group: Object3D; axis: Vector3; limits: { lower: number; upper: number }; angle: number; extra: number }

const MOVED_RAD = 0.001; // less than this is not worth a new picture
const CREASE_COS = Math.cos((32 * Math.PI) / 180);

/** Normals that keep edges sharp and round parts smooth. The model files have none. */
export function creased(source: BufferGeometry): BufferGeometry {
  const geometry = source.index ? source.toNonIndexed() : source;
  const points = geometry.attributes.position!;
  const faces: { area: Vector3; unit: Vector3 }[] = [];
  const around = new Map<string, number[]>();
  const keys: string[] = [];
  const [a, b, c] = [new Vector3(), new Vector3(), new Vector3()];
  for (let i = 0; i < points.count; i += 3) {
    a.fromBufferAttribute(points, i);
    b.fromBufferAttribute(points, i + 1).sub(a);
    c.fromBufferAttribute(points, i + 2).sub(a);
    const area = b.clone().cross(c);
    faces.push({ area, unit: area.clone().normalize() });
  }
  for (let i = 0; i < points.count; i++) {
    const key = [points.getX(i), points.getY(i), points.getZ(i)].map((value) => Math.round(value * 1e5)).join();
    keys.push(key);
    const faceIndex = Math.floor(i / 3);
    const same = around.get(key);
    if (same) same.push(faceIndex); else around.set(key, [faceIndex]);
  }
  const normals = new Float32Array(points.count * 3);
  const sum = new Vector3();
  for (let i = 0; i < points.count; i++) {
    const own = faces[Math.floor(i / 3)]!;
    sum.set(0, 0, 0);
    for (const index of around.get(keys[i]!)!) if (faces[index]!.unit.dot(own.unit) > CREASE_COS) sum.add(faces[index]!.area);
    sum.normalize().toArray(normals, i * 3);
  }
  geometry.setAttribute("normal", new BufferAttribute(normals, 3));
  return geometry;
}

/** One arm: a fixed frame for each joint of the URDF, and in it the part that turns. */
export class Arm {
  readonly root: Object3D;
  private readonly turning = new Map<string, Turning>();
  private readonly links = new Map<string, Object3D>();
  private marked: { joint: string; before: [Mesh, Material | Material[]][] } | null = null;

  constructor(private readonly model: ArmModel, parts: Object3D, materials: { print: Material; motor: Material }, solid: boolean) {
    const links = new Map(parts.children.map((node) => [node.name, node as Object3D]));
    this.root = links.get(model.root) ?? new Group();
    const placed = new Map([[model.root, this.root]]);
    const waiting = [...model.joints];
    for (;;) {
      const index = waiting.findIndex((joint) => placed.has(joint.parent));
      if (index < 0) break;
      const joint = waiting.splice(index, 1)[0]!;
      const frame = new Group();
      frame.position.fromArray(joint.xyz);
      frame.rotation.set(...joint.rpy, "ZYX");
      const child = links.get(joint.child) ?? new Group();
      frame.add(child);
      placed.get(joint.parent)!.add(frame);
      placed.set(joint.child, child);
      if (joint.type !== "fixed") {
        this.turning.set(joint.name, {
          group: child, axis: new Vector3().fromArray(joint.axis!).normalize(),
          limits: { lower: joint.lower!, upper: joint.upper! }, angle: 0, extra: 0,
        });
      }
    }
    this.links = placed;
    this.root.traverse((node) => {
      if (!(node instanceof Mesh)) return;
      const motor = node.name.startsWith("motor") || node.parent?.name.startsWith("motor");
      node.material = motor ? materials.motor : materials.print;
      node.castShadow = node.receiveShadow = solid;
    });
  }

  /** True when a joint moved enough to see it. */
  pose(joints: RobotJoint[], values: Record<string, number>): boolean {
    let moved = false;
    for (const { name, unit } of joints) {
      const part = this.turning.get(name);
      const angle = part ? toRadians(unit, values[name], part.limits) : null;
      if (!part || angle === null || Math.abs(angle - part.angle) < MOVED_RAD) continue;
      part.angle = angle;
      part.group.quaternion.setFromAxisAngle(part.axis, angle + part.extra);
      moved = true;
    }
    return moved;
  }

  /** Every joint in its middle, as the model has it. */
  straighten() {
    for (const part of this.turning.values()) {
      part.angle = 0;
      part.group.quaternion.setFromAxisAngle(part.axis, part.extra);
    }
  }

  /** Colours what this joint turns, up to the next joint; null: nothing. True when that changed. */
  mark(joint: string | null, material: Material): boolean {
    if ((this.marked?.joint ?? null) === joint) return false;
    for (const [mesh, before] of this.marked?.before ?? []) mesh.material = before;
    this.marked = null;
    const link = joint === null ? undefined : this.links.get(this.model.joints.find(({ name }) => name === joint)?.child ?? "");
    if (joint === null || !link) return true;
    const others = new Set([...this.links.values()].filter((one) => one !== link));
    const before: [Mesh, Material | Material[]][] = [];
    const visit = (node: Object3D) => {
      if (others.has(node)) return;
      if (node instanceof Mesh) { before.push([node, node.material]); node.material = material; }
      node.children.forEach(visit);
    };
    visit(link);
    this.marked = { joint, before };
    return true;
  }

  /** The link that carries the gripper's moving part. */
  private hand(joints: RobotJoint[]) {
    const name = joints.find(({ group }) => group === "gripper")?.name;
    return this.model.joints.find((joint) => joint.name === name)?.parent;
  }

  /** The simulated gripper can sit turned on its wrist; the joint values do not say so. True when
   * that changed. */
  turnGripper(joints: RobotJoint[], degrees: number): boolean {
    const hand = this.hand(joints);
    const part = this.turning.get(this.model.joints.find(({ child }) => child === hand)?.name ?? "");
    const extra = (degrees * Math.PI) / 180;
    if (!part || part.extra === extra) return false;
    part.extra = extra;
    part.group.quaternion.setFromAxisAngle(part.axis, part.angle + extra);
    return true;
  }

  /** What is fixed to the gripper goes here. */
  held(joints: RobotJoint[]): Object3D | null { return this.links.get(this.hand(joints) ?? "") ?? null; }

  /** Where the gripper grasps, in the frame of the arm. */
  tip(joints: RobotJoint[]): Vector3 | null {
    const hand = this.hand(joints);
    const frame = this.links.get(this.model.joints.find(({ type, parent }) => type === "fixed" && parent === hand)?.child ?? "");
    if (!frame) return null;
    this.root.updateWorldMatrix(true, true);
    return this.root.parent!.worldToLocal(frame.getWorldPosition(new Vector3()));
  }
}
