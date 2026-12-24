import { BufferAttribute, Group, Mesh, Vector3, type BufferGeometry, type Material, type Object3D } from "three";
import type { RobotJoint } from "../../api/types.gen";
import { toRadians } from "./mapping";

interface Joint {
  name: string; type: string; parent: string; child: string;
  xyz: [number, number, number]; rpy: [number, number, number];
  axis?: [number, number, number]; lower?: number; upper?: number;
}
export interface ArmModel { model: string; root: string; joints: Joint[] }
interface Turning { group: Object3D; axis: Vector3; limits: { lower: number; upper: number }; angle: number }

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

  constructor(model: ArmModel, parts: Object3D, materials: { print: Material; motor: Material }, solid: boolean) {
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
          limits: { lower: joint.lower!, upper: joint.upper! }, angle: 0,
        });
      }
    }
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
      part.group.quaternion.setFromAxisAngle(part.axis, angle);
      moved = true;
    }
    return moved;
  }
}
