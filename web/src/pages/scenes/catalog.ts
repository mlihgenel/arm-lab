import shapes from "../../api/scene.gen.json";
import type { Light } from "./light";
import type { Piece } from "./solids";

/** One number, or [from, to]: a new place is drawn from there for every episode. */
export type Span = number | [number, number];
export type Size = [number, number, number];
export type ObjectShape = keyof typeof shapes.objects;
export type ContainerShape = keyof typeof shapes.containers;
export type Material = keyof typeof shapes.materials;
export type View = "behind" | "side" | "top";
/** `custom`: made of `parts`, and as large as they are together. `fixed`: it stays where it is. */
export interface ThingPart { id: string; shape: ObjectShape | "custom"; size?: Size; parts?: Piece[]; mass: number; color: string; fixed?: true; start: { x: Span; y: Span; turn: Span } }
export interface ContainerPart { id: string; shape: ContainerShape; inner: [number, number]; height: number; at: [number, number]; turn: number; color: string }
/** The file of a scene, as `GET /api/scenes/{name}` gives it: metres and degrees. */
export interface SceneFile {
  version: 1; title: string; look: string; light?: Light;
  table: { size: [number, number]; material: Material; color?: string };
  objects: ThingPart[]; containers: ContainerPart[];
  task: { put: string; in: string; text: string };
  cameras: { scene: { from?: View; pos?: Size; target?: Size; fov?: number } };
}
interface Thing { size: number[]; smallest: number; largest: number; mass: number; color: string; round: number; fixed: boolean }
interface Holder { inner: number[]; height: number; lowest: number; highest: number; color: string; round: boolean }

/** What a scene can hold, with the limits that the agent keeps to. */
export const OBJECTS: Record<ObjectShape, Thing> = shapes.objects;
export const CONTAINERS: Record<ContainerShape, Holder> = shapes.containers;
export const { materials: MATERIALS, parts: MOST_PARTS, wall: WALL, bottom: BOTTOM, sides: CUP_SIDES, table: TABLE, arm: ARM, pencil: PENCIL } = shapes;
export const [NEAREST, FARTHEST] = shapes.reach as [number, number];
export const LOOKS = shapes.looks;
export const { smallest: SMALLEST, largest: LARGEST } = shapes.custom; // of something made of parts
export const SHAPES = [...Object.keys(OBJECTS), ...Object.keys(CONTAINERS)] as (ObjectShape | ContainerShape)[];
export const isContainer = (shape: string): shape is ContainerShape => shape in CONTAINERS;
