import shapes from "../../api/scene.gen.json";
import type { SceneLight } from "../../state/scene3d";
import type { SceneFile, Size } from "./catalog";

// The light of a scene. The agent says the same about it: armlab/sim/scenelook.py.

/** It hangs at `from`, shines at `to` and lights a circle, `width` degrees wide. */
export interface Lamp { from: Size; to: Size; level: number; color: string; width: number; shadow: boolean; enabled: boolean }
/** What is left out is as in the look. A level of 1 is as in the studio. */
export interface Light { level: number; around?: number; background?: [string, string]; sources?: Lamp[] }

const { most: MOST, to: MIDDLE, width: WIDTH, color: COLOR, source: SOURCE, around: AROUND } = shapes.light as { most: number; to: Size; width: number; color: string; source: number; around: number };
const READY = shapes.lights as unknown as Record<string, SceneLight>;
export { MOST as MOST_LAMPS };
/** What the agent takes: how far a lamp hangs from the arm, and how high, in metres. */
export const ASIDE = 3;
export const [LOWEST, HIGHEST] = [0.05, 3];
const NEAR = [1.5, 1.5, 2] as const; // a hand does not pull it further than this
const APART = 0.1; // from what it shines at
// A ready light comes from one direction. As a lamp this far away it looks about the same.
const READY_M = 0.8, READY_WIDTH = 120, READY_MORE = 1.2;
const FREE: Size[] = [[0.22, -0.35, 0.5], [0.22, 0.35, 0.5], [0.55, 0, 0.5], [0.55, -0.35, 0.5], [0.55, 0.35, 0.5]]; // where a new one hangs

const by = (color: number[], level: number) => color.map((part) => part * level) as Size;
const parts = (color: string) => [1, 3, 5].map((n) => parseInt(color.slice(n, n + 2), 16) / 255);
const hex = (color: number[]) => `#${color.map((part) => Math.round(Math.min(1, part) * 255).toString(16).padStart(2, "0")).join("")}`;
const tidy = (value: number, digits = 3) => Math.round(value * 10 ** digits) / 10 ** digits + 0;
const between = (value: number, low: number, high: number) => Math.min(Math.max(value, low), high);
const ready = (look: string) => READY[look] ?? READY.studio!;

export function shown(look: string, light: Light | undefined): SceneLight {
  const { level, around, background, sources } = light ?? { level: 1 };
  const own = sources?.filter(({ enabled }) => enabled)
    .map(({ from, to, color, level: mine, shadow, width }) => ({ pos: from, to, color: by(parts(color), SOURCE * mine), shadow, width }));
  return {
    sources: (own ?? ready(look).sources).map((one) => ({ ...one, color: by(one.color, level) })),
    ambient: by(around === undefined ? ready(look).ambient : [1, 1, 1].map(() => AROUND * around), level),
    background: background ?? (ready(look).background.map((color) => hex(by(parts(color), Math.min(1, level)))) as [string, string]),
  };
}
/** Bright and even: the panel shows such a scene in its own light. */
export const isPlain = ({ look, light }: SceneFile) => look === "studio" && !light;

/** The lamps of a scene. A ready light has some too: the first change of one makes them those of the scene. */
export const lampsOf = ({ look, light }: SceneFile): Lamp[] => light?.sources ?? ready(look).sources.map(({ pos, to, color, shadow }) => {
  const most = Math.max(...color);
  const way = pos.map((value, axis) => value - to[axis]!);
  const from = way.map((part, axis) => tidy(to[axis]! + (part / Math.hypot(...way)) * READY_M)) as Size;
  return { from, to, level: tidy((most / SOURCE) * READY_MORE, 2), color: hex(by(color, 1 / most)), width: READY_WIDTH, shadow, enabled: true };
});

const change = (scene: SceneFile, to: Partial<Light>): SceneFile => ({ ...scene, light: { ...(scene.light ?? { level: 1 }), ...to } });
/** The same for everything, also for a look. Back at 1 a look is only itself. */
export function withLevel(scene: SceneFile, level: number): SceneFile {
  const next = change(scene, { level: tidy(level, 2) });
  return next.light!.level === 1 && Object.keys(next.light!).length === 1 ? { ...scene, light: undefined } : next;
}
export const withAround = (scene: SceneFile, around: number) => change(scene, { around: tidy(around, 2) });
export function withBackground(scene: SceneFile, half: 0 | 1, color: string) {
  const background = [...shown(scene.look, scene.light).background] as [string, string];
  background[half] = color;
  return change(scene, { background });
}
export const withLook = (scene: SceneFile, look: string): SceneFile => ({ ...scene, look, light: undefined });

const withLamps = (scene: SceneFile, to: (lamps: Lamp[]) => Lamp[]) => {
  const around = tidy(ready(scene.look).ambient.reduce((sum, part) => sum + part, 0) / 3 / AROUND, 2);
  return change(scene, { around: scene.light?.around ?? around, sources: to(lampsOf(scene)) });
};
export const ownLight = (scene: SceneFile) => (scene.light?.sources ? scene : withLamps(scene, (lamps) => lamps));
export function withLamp(scene: SceneFile): SceneFile | null {
  const there = lampsOf(scene);
  if (there.length >= MOST) return null;
  const from = FREE.find((place) => there.every((lamp) => far(lamp.from, place) > APART)) ?? FREE[0]!;
  return withLamps(scene, (lamps) => [...lamps, { from, to: MIDDLE, level: 0.8, color: COLOR, width: WIDTH, shadow: true, enabled: true }]);
}
export const withoutLamp = (scene: SceneFile, index: number) => withLamps(scene, (lamps) => lamps.filter((_, n) => n !== index));
export const changeLamp = (scene: SceneFile, index: number, to: Partial<Lamp>) => withLamps(scene, (lamps) => lamps.map((lamp, n) => (n === index ? { ...lamp, ...to } : lamp)));

const far = (a: Size, b: Size) => Math.hypot(...a.map((value, axis) => value - b[axis]!));
/** The agent refuses a lamp that hangs on the point it shines at: it goes higher then. */
const apart = ({ from, to }: Pick<Lamp, "from" | "to">) => ({ from: far(from, to) < APART ? [from[0], from[1], tidy(to[2] + APART)] as Size : from, to });
/** Hang a lamp there; it goes on shining at the same point. */
export function hang(scene: SceneFile, index: number, x: number, y: number, z: number): SceneFile {
  const lamp = lampsOf(scene)[index];
  if (!lamp) return scene;
  const from: Size = [tidy(between(x, -ASIDE, ASIDE)), tidy(between(y, -ASIDE, ASIDE)), tidy(between(z, LOWEST, HIGHEST))];
  return changeLamp(scene, index, apart({ from, to: lamp.to }));
}
/** The same with the hand in the view: a small move there can be a large one in the scene. */
export function pull(scene: SceneFile, index: number, ...to: Size): SceneFile {
  const from = lampsOf(scene)[index]?.from;
  if (!from) return scene;
  const [x, y, z] = to.map((value, axis) => { const most = Math.max(NEAR[axis]!, Math.abs(from[axis]!)); return between(value, -most, most); }) as Size;
  return hang(scene, index, x, y, z);
}
/** Shine at this point, as high above the table as before. */
export function aimAt(scene: SceneFile, index: number, x: number, y: number): SceneFile {
  const lamp = lampsOf(scene)[index];
  return lamp ? changeLamp(scene, index, apart({ from: lamp.from, to: [tidy(between(x, -1, 1)), tidy(between(y, -1, 1)), lamp.to[2]] })) : scene;
}
