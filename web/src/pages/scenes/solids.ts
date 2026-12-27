import shapes from "../../api/scene.gen.json";

// What armlab/sim/solids.py works out, for a scene that is not saved yet.

type Three = [number, number, number];
type Turn = [w: number, x: number, y: number, z: number];
export type PartShape = "box" | "cylinder" | "sphere" | "cone" | "wedge" | "triangle" | "ring";
/** One part of an object. `at` is its middle, `turn` is in degrees about x, then y, then z of the object. */
export interface Piece { shape: PartShape; size: Three; at: Three; turn: Three; color?: string; wall?: number }
export interface Solid { kind: "box" | "cylinder" | "sphere" | keyof typeof HULLS; size: Three; pos: Three; quat: Turn }

export const HULLS = shapes.hulls as Record<"cone" | "wedge" | "triangle", { vertices: number[][]; faces: number[][] }>;
const SIDES = shapes.ring;
const UPRIGHT: Turn = [1, 0, 0, 0];
const CORNERS = [-0.5, 0.5].flatMap((x) => [-0.5, 0.5].flatMap((y) => [-0.5, 0.5].map((z) => [x, y, z])));

const times = ([aw, ax, ay, az]: Turn, [bw, bx, by, bz]: Turn): Turn => [
  aw * bw - ax * bx - ay * by - az * bz, aw * bx + ax * bw + ay * bz - az * by,
  aw * by - ax * bz + ay * bw + az * bx, aw * bz + ax * by - ay * bx + az * bw];
export function quatOf(degrees: Three): Turn {
  const [x, y, z] = degrees.map((angle) => (angle * Math.PI) / 360) as Three;
  return times([Math.cos(z), 0, 0, Math.sin(z)], times([Math.cos(y), 0, Math.sin(y), 0], [Math.cos(x), Math.sin(x), 0, 0]));
}
const rows = ([w, x, y, z]: Turn): Three[] => [
  [1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)],
  [2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)],
  [2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)]];
const apply = (quat: Turn, [x, y, z]: number[]) => rows(quat).map(([a, b, c]) => a * x! + b * y! + c * z!) as Three;
const plus = (a: Three, b: Three): Three => [a[0] + b[0], a[1] + b[1], a[2] + b[2]];

/** What a part is made of: a ring is a circle of boxes, everything else is itself. */
export function solidsOf({ shape, size, at, turn, wall }: Piece): Solid[] {
  const made: Solid[] = [];
  if (shape !== "ring") made.push({ kind: shape, size, pos: [0, 0, 0], quat: UPRIGHT });
  else {
    const [thick, half] = [wall ?? size[0] / 5, Math.PI / SIDES];
    const reach = (size[0] / 2) * Math.cos(half) - thick / 2;
    for (let n = 0; n < SIDES; n++) {
      const angle = 2 * n * half;
      made.push({ kind: "box", size: [thick, size[0] * Math.sin(half), size[2]], pos: [reach * Math.cos(angle), reach * Math.sin(angle), 0], quat: quatOf([0, 0, (angle * 180) / Math.PI]) });
    }
  }
  const quat = quatOf(turn);
  return made.map((solid) => ({ ...solid, pos: plus(apply(quat, solid.pos), at), quat: times(quat, solid.quat) }));
}
/** The lowest and the highest x, y and z. */
export function bounds(solids: Solid[]): [Three, Three] {
  const [low, high]: [Three, Three] = [[Infinity, Infinity, Infinity], [-Infinity, -Infinity, -Infinity]];
  const take = (point: Three) => point.forEach((value, axis) => { low[axis] = Math.min(low[axis]!, value); high[axis] = Math.max(high[axis]!, value); });
  for (const { kind, size, pos, quat } of solids) {
    if (kind === "sphere" || kind === "cylinder") {
      const half = kind === "sphere" ? size.map((side) => side / 2) as Three
        : rows(quat).map(([x, y, z]) => (Math.abs(z) * size[2]) / 2 + (size[0] / 2) * Math.hypot(x, y)) as Three;
      take(plus(pos, half)); take(plus(pos, half.map((side) => -side) as Three));
    } else for (const corner of kind === "box" ? CORNERS : HULLS[kind].vertices) take(plus(apply(quat, corner.map((value, axis) => value * size[axis]!)), pos));
  }
  return [low, high];
}
/** What an object is made of, with the colour of each solid. The middle of all is the origin. */
export function assembled(parts: Piece[], color: string): (Solid & { color: string })[] {
  const made = parts.flatMap((part) => solidsOf(part).map((solid) => ({ ...solid, color: part.color ?? color })));
  const [low, high] = bounds(made);
  const middle = low.map((from, axis) => -(from + high[axis]!) / 2) as Three;
  return made.map((solid) => ({ ...solid, pos: plus(solid.pos, middle) }));
}
/** The whole length of an object along x, y and z. */
export function sizeOf({ size, parts }: { shape: string; size?: Three; parts?: Piece[] }): Three {
  if (size) return size;
  const [low, high] = bounds((parts ?? []).flatMap(solidsOf));
  return high.map((to, axis) => to - low[axis]!) as Three;
}
