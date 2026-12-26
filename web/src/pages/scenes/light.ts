import shapes from "../../api/scene.gen.json";
import type { SceneLight } from "../../state/scene3d";
import type { SceneFile, Size } from "./catalog";

// The light of a scene. The agent says the same about it: armlab/sim/scenelook.py.

export type Kind = "daylight" | "lamp";
export interface Lamp { kind: Kind; from: Size; to: Size; level: number; color: string; width?: number; shadow: boolean }
/** What is left out is as in the look. A level of 1 is as in the studio. */
export interface Light { level: number; around?: number; sky?: [string, string]; sources?: Lamp[] }
/** Where a light comes from, as a person says it: degrees around the table (0 is ahead of the arm, 90 its left), degrees above it, and metres. */
export interface Aim { direction: number; height: number; far: number }

const { most: MOST, to: MIDDLE, width: WIDTH, colors: COLORS, source: SOURCE, around: AROUND } = shapes.light as { most: number; to: Size; width: number; colors: Record<Kind, string>; source: number; around: number };
const READY = shapes.lights as unknown as Record<string, SceneLight>;
export { MOST as MOST_LIGHTS };

const by = (color: number[], level: number) => color.map((part) => part * level) as Size;
const parts = (color: string) => [1, 3, 5].map((n) => parseInt(color.slice(n, n + 2), 16) / 255);
const hex = (color: number[]) => `#${color.map((part) => Math.round(Math.min(1, part) * 255).toString(16).padStart(2, "0")).join("")}`;
const tidy = (value: number, digits = 3) => Math.round(value * 10 ** digits) / 10 ** digits + 0;
const between = (value: number, low: number, high: number) => Math.min(Math.max(value, low), high);

export function shown(look: string, light: Light | undefined): SceneLight {
  const ready = READY[look] ?? READY.studio!;
  const { level, around, sky, sources } = light ?? { level: 1 };
  const own = sources?.map(({ from, to, color, level: mine, shadow, width }) => ({ pos: from, to, color: by(parts(color), SOURCE * mine), shadow, width: width ?? null }));
  return {
    sources: (own ?? ready.sources).map((one) => ({ ...one, color: by(one.color, level) })),
    ambient: by(around === undefined ? ready.ambient : [1, 1, 1].map(() => AROUND * around), level),
    sky: sky ?? (ready.sky.map((color) => hex(by(parts(color), Math.min(1, level)))) as [string, string]),
  };
}
/** Bright and even: the panel shows such a scene in its own light. */
export const isPlain = ({ look, light }: SceneFile) => look === "studio" && !light;

export function aim({ from, to }: Lamp): Aim {
  const [x, y, z] = from.map((value, axis) => value - to[axis]!) as Size;
  const far = Math.hypot(x, y, z);
  return { direction: tidy((Math.atan2(y, x) * 180) / Math.PI, 1), height: tidy((Math.asin(z / far) * 180) / Math.PI, 1), far: tidy(far) };
}
const NEAREST = 0.06; // the agent takes 5 cm, and the place is rounded
/** The light comes from there now, no farther and no nearer than the agent takes it and never from below. */
export function aimed(lamp: Lamp, { direction, height, far }: Aim): Lamp {
  const [a, b] = [(direction * Math.PI) / 180, (height * Math.PI) / 180];
  const way = [Math.cos(b) * Math.cos(a), Math.cos(b) * Math.sin(a), Math.sin(b)];
  const from = way.map((part, axis) => tidy(between(lamp.to[axis]! + part * Math.max(far, NEAREST), axis === 2 ? 0.05 : -3, 3), 4)) as Size;
  return { ...lamp, from };
}

const light = (scene: SceneFile, to: Partial<Light>): SceneFile => ({ ...scene, light: { ...(scene.light ?? { level: 1 }), ...to } });
/** The same for everything, also for a look. Back at 1 a look is only itself. */
export function withLevel(scene: SceneFile, level: number): SceneFile {
  const next = light(scene, { level: tidy(level, 2) });
  return next.light!.level === 1 && Object.keys(next.light!).length === 1 ? { ...scene, light: undefined } : next;
}
export const withAround = (scene: SceneFile, around: number) => light(scene, { around: tidy(around, 2) });
export const withSky = (scene: SceneFile, half: 0 | 1, color: string) => {
  const sky = [...shown(scene.look, scene.light).sky] as [string, string];
  sky[half] = color;
  return light(scene, { sky });
};
/** The lights of the look become lights that can be changed. */
export function ownLight(scene: SceneFile): SceneFile {
  if (scene.light?.sources) return scene;
  const { sources, ambient } = READY[scene.look] ?? READY.studio!;
  const own = sources.map(({ pos, to, color, shadow }): Lamp => {
    const most = Math.max(...color);
    return { kind: "daylight", from: pos, to, level: tidy(most / SOURCE, 2), color: hex(by(color, 1 / most)), shadow };
  });
  const around = tidy(ambient.reduce((sum, part) => sum + part, 0) / 3 / AROUND, 2);
  return light(scene, { around: scene.light?.around ?? around, sources: own });
}
export const withLook = (scene: SceneFile, look: string): SceneFile => ({ ...scene, look, light: undefined });

const lamps = (scene: SceneFile, to: (sources: Lamp[]) => Lamp[]) => light(scene, { sources: to(scene.light?.sources ?? []) });
export function withLamp(scene: SceneFile, kind: Kind): SceneFile | null {
  if ((scene.light?.sources?.length ?? 0) >= MOST) return null;
  const from: Size = kind === "lamp" ? [0.22, -0.4, 0.6] : [0.9, 0.9, 1];
  return lamps(scene, (all) => [...all, { kind, from, to: MIDDLE, level: 0.8, color: COLORS[kind], ...(kind === "lamp" ? { width: WIDTH } : {}), shadow: true }]);
}
export const withoutLamp = (scene: SceneFile, index: number) => lamps(scene, (all) => all.filter((_, n) => n !== index));
export const changeLamp = (scene: SceneFile, index: number, to: Partial<Lamp>) => lamps(scene, (all) => all.map((lamp, n) => {
  if (n !== index) return lamp;
  const { width, ...next } = { ...lamp, ...to };
  return next.kind === "lamp" ? { ...next, width: width ?? WIDTH } : next;
}));
