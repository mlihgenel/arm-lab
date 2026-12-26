import type { Geom, Scene3d } from "../../state/scene3d";
import { BOTTOM, CUP_SIDES, MATERIALS, PENCIL, TABLE, WALL, type ContainerPart, type SceneFile, type ThingPart } from "./catalog";
import { mid } from "./draft";
import { isPlain, shown } from "./light";
import { assembled, HULLS, sizeOf, type PartShape, type Piece } from "./solids";

type Turn = Geom["quat"];
type Point = Geom["pos"];
const UPRIGHT: Turn = [1, 0, 0, 0];
const LIFT = 0.0005;
const around = (radians: number): Turn => [Math.cos(radians / 2), 0, 0, Math.sin(radians / 2)];
/** Something may be called "table" as well. */
export const drawnAs = (id: string) => `item-${id}`;
export const idOf = (drawn: string) => drawn.slice("item-".length);
const turned = (degrees: number) => around((degrees * Math.PI) / 180);

function thing(part: ThingPart): Geom[] {
  const { shape, color } = part;
  if (shape === "pencil") return [{ shape: "mesh", vertices: PENCIL.vertices, faces: PENCIL.faces, pos: [0, 0, 0], quat: UPRIGHT, color }];
  const pieces: Piece[] = part.parts ?? [{ shape: shape as PartShape, size: sizeOf(part), at: [0, 0, 0], turn: [0, 0, 0] }];
  return assembled(pieces, color).map(({ kind, size, ...at }): Geom => {
    if (kind === "box") return { shape: kind, size, ...at };
    if (kind === "cylinder") return { shape: kind, width: size[0], height: size[2], ...at };
    if (kind === "sphere") return { shape: kind, width: size[0], ...at };
    const { vertices, faces } = HULLS[kind];
    return { shape: "mesh", vertices: vertices.flatMap((point) => point.map((value, axis) => value * size[axis]!)), faces: faces.flat(), ...at };
  });
}
const stands = (part: ThingPart) => ({ pos: [mid(part.start.x), mid(part.start.y), sizeOf(part)[2] / 2 + LIFT] as Point, quat: turned(mid(part.start.turn)) });

function container({ shape, inner, height, color }: ContainerPart): Geom[] {
  const [length, width] = inner;
  const middle = BOTTOM + height / 2;
  const box = (pos: Point, size: Point, quat = UPRIGHT): Geom => ({ shape: "box", size, pos, quat, color });
  if (shape === "cup") {
    const reach = length / 2 + WALL / 2;
    const step = (2 * Math.PI) / CUP_SIDES;
    const side: Point = [WALL, 2 * (length / 2 + WALL) * Math.tan(step / 2), height];
    return [
      { shape: "cylinder", width: length + 2 * WALL, height: BOTTOM, pos: [0, 0, BOTTOM / 2], quat: UPRIGHT, color },
      ...Array.from({ length: CUP_SIDES }, (_, n) => box([reach * Math.cos(n * step), reach * Math.sin(n * step), middle], side, around(n * step))),
    ];
  }
  const walls = [1, -1].flatMap((sign) => [
    box([sign * (length / 2 + WALL / 2), 0, middle], [WALL, width + 2 * WALL, height]),
    box([0, sign * (width / 2 + WALL / 2), middle], [length, WALL, height]),
  ]);
  return [box([0, 0, BOTTOM / 2], [length + 2 * WALL, width + 2 * WALL, BOTTOM]), ...walls];
}

/** What `armlab.sim.scene3d.describe` says about the same file: a draft is drawn without asking. */
export function describe(name: string, file: SceneFile): Scene3d {
  const { size, material, color } = file.table;
  const top: Geom = { shape: "box", size: [...size, TABLE.thick], pos: TABLE.middle as Point, quat: UPRIGHT, ...(color ? { color } : { color: MATERIALS[material], surface: material }) };
  return {
    scene: name,
    statics: [
      { id: "table", pos: [0, 0, 0], quat: UPRIGHT, geoms: [top] },
      ...file.containers.map((part) => ({ id: drawnAs(part.id), pos: [...part.at, 0] as Point, quat: turned(part.turn), geoms: container(part) })),
      ...file.objects.filter(({ fixed }) => fixed).map((part) => ({ id: drawnAs(part.id), ...stands(part), geoms: thing(part) })),
    ],
    bodies: file.objects.filter(({ fixed }) => !fixed).map((part) => ({ id: drawnAs(part.id), geoms: thing(part) })),
    ...(isPlain(file) ? {} : { light: shown(file.look, file.light) }),
  };
}

/** The same for the editor: what stays in its place can be moved too, and everything has a place. An object with an area stands in its middle. */
export function arranged(file: SceneFile): { drawn: Scene3d; places: Record<string, number[]> } {
  const { statics, bodies, light } = describe("draft", file);
  const places: Record<string, number[]> = {};
  for (const { id, at, turn } of file.containers) places[drawnAs(id)] = [...at, 0, ...turned(turn)];
  for (const part of file.objects) { const { pos, quat } = stands(part); places[drawnAs(part.id)] = [...pos, ...quat]; }
  return {
    drawn: { scene: "draft", statics: statics.slice(0, 1), bodies: [...statics.slice(1).map(({ id, geoms }) => ({ id, geoms })), ...bodies], light },
    places,
  };
}
