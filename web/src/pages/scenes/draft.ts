import { ARM, CONTAINERS, FARTHEST, isContainer, LARGEST, MOST_PARTS, NEAREST, OBJECTS, SMALLEST, TABLE, WALL, type ContainerPart, type ContainerShape, type ObjectShape, type SceneFile, type Size, type Span, type ThingPart } from "./catalog";
import { bounds, sizeOf, solidsOf } from "./solids";

// Changes of a scene that is not saved yet. Each gives a new scene and leaves the old one as it is.

const STEP = 0.005;
const FARTHEST_START = 1; // metres from the arm, along x and y: `Position` in armlab/sim/scenefile.py
const LEAST_AREA = 0.01;
const NEW_AREA = 0.05;
const APART = 0.03; // room for the gripper around something new
const NAMES: Record<ObjectShape | ContainerShape, string> = { box: "block", cylinder: "can", sphere: "ball", pencil: "pencil", cone: "cone", wedge: "ramp", triangle: "triangle", bin: "bin", tray: "tray", cup: "cup" };
const ID = /^[a-z0-9][a-z0-9-]{0,39}$/;

const tidy = (value: number) => Math.round(value * 1e4) / 1e4 + 0; // tenths of a millimetre, and no -0
const snap = (value: number) => tidy(Math.round(value / STEP) * STEP);
export const mid = (span: Span) => (typeof span === "number" ? span : tidy((span[0] + span[1]) / 2));
export const isArea = ({ start }: ThingPart) => typeof start.x !== "number" || typeof start.y !== "number";
const half = (span: Span) => (typeof span === "number" ? 0 : (span[1] - span[0]) / 2);
export const find = (scene: SceneFile, id: string | null) => scene.objects.find((one) => one.id === id) ?? scene.containers.find((one) => one.id === id);
export const sentence = (put: string, into: string) => `Put the ${put} in the ${into}`;
const same = (parts: ThingPart[] | ContainerPart[], id: string) => parts.some((one) => one.id === id);

function edit(scene: SceneFile, id: string, thing: (part: ThingPart) => ThingPart, container: (part: ContainerPart) => ContainerPart): SceneFile {
  return {
    ...scene,
    objects: scene.objects.map((part) => (part.id === id ? thing(part) : part)),
    containers: scene.containers.map((part) => (part.id === id ? container(part) : part)),
  };
}

/** Half of what a part covers along x and y, whichever way it may be turned. */
function covers(part: ThingPart | ContainerPart): [number, number] {
  const [length, width] = "inner" in part ? part.inner.map((side) => side + 2 * WALL) as [number, number] : sizeOf(part);
  const round = part.shape === "cup" || part.shape === "cylinder" || part.shape === "sphere" || part.shape === "cone";
  if (round) { const wide = (length / 2) * (part.shape === "cup" ? 1.056 : 1.02); return [wide, wide]; } // the agent puts a polygon around it
  const turn = "inner" in part ? part.turn : part.start.turn;
  if (typeof turn !== "number") { const far = Math.hypot(length, width) / 2; return [far, far]; }
  const [c, s] = [Math.abs(Math.cos((turn * Math.PI) / 180)), Math.abs(Math.sin((turn * Math.PI) / 180))];
  return [(c * length + s * width) / 2, (s * length + c * width) / 2];
}

/** From where to where something may start that covers `reach` on each side: on the table, and no
 *  farther than the agent allows. Something too big for the table stays in its middle. */
function room(scene: SceneFile, axis: 0 | 1, reach: number): [number, number] {
  const middle = TABLE.middle[axis]!;
  const free = Math.max(0, scene.table.size[axis] / 2 - reach);
  const [from, to] = [Math.max(middle - free, -FARTHEST_START), Math.min(middle + free, FARTHEST_START)];
  return [Math.ceil(from * 1e4 - 1e-6) / 1e4, Math.floor(to * 1e4 + 1e-6) / 1e4];
}
/** The nearest place in steps of 5 mm that keeps `reach` around it on the table. */
function onTable(scene: SceneFile, axis: 0 | 1, value: number, reach: number): number {
  const [from, to] = room(scene, axis, reach);
  const low = Math.ceil((from - 1e-9) / STEP) * STEP;
  const high = Math.floor((to + 1e-9) / STEP) * STEP;
  return low > high ? tidy((from + to) / 2) : tidy(Math.min(Math.max(snap(value), low), high));
}
/** The same for a span around `at`. One that is wider than the room fills it. */
function onTableSpan(scene: SceneFile, axis: 0 | 1, at: number, reach: number, span: Span): Span {
  if (typeof span === "number") return onTable(scene, axis, at, reach);
  return spread(onTable(scene, axis, at, reach + half(span)), span, room(scene, axis, reach));
}
/** `limits`: never beyond them, not even by rounding. */
const spread = (at: number, span: Span, [from, to] = [-Infinity, Infinity]): Span =>
  (typeof span === "number" ? at : [Math.max(tidy(at - half(span)), from), Math.min(tidy(at + half(span)), to)]);

/** Put the middle of a part there: on the table, in steps of 5 mm. */
export function place(scene: SceneFile, id: string, x: number, y: number): SceneFile {
  return edit(scene, id, (part) => {
    const [wide, deep] = covers(part);
    const { start } = part;
    return { ...part, start: {
      ...start, x: onTableSpan(scene, 0, x, wide, start.x), y: onTableSpan(scene, 1, y, deep, start.y),
    } };
  }, (part) => {
    const [wide, deep] = covers(part);
    return { ...part, at: [onTable(scene, 0, x, wide), onTable(scene, 1, y, deep)] };
  });
}
export function where(scene: SceneFile, id: string): [number, number] | null {
  const part = find(scene, id);
  return !part ? null : "inner" in part ? part.at : [mid(part.start.x), mid(part.start.y)];
}
export function nudge(scene: SceneFile, id: string, right: number, away: number): SceneFile {
  const at = where(scene, id);
  return at ? place(scene, id, at[0] + right * STEP, at[1] + away * STEP) : scene;
}

/** Pull one corner of a start area; `corner` has the sign of its side along x and y. */
export function stretch(scene: SceneFile, id: string, corner: [number, number], x: number, y: number): SceneFile {
  const pull = (axis: 0 | 1, span: Span, to: number, reach: number): Span => {
    const [low, high] = typeof span === "number" ? [span, span] : span;
    const end = onTable(scene, axis, to, reach);
    return corner[axis]! > 0 ? [low, Math.max(end, tidy(low + LEAST_AREA))] : [Math.min(end, tidy(high - LEAST_AREA)), high];
  };
  const next = edit(scene, id, (part) => {
    const [wide, deep] = covers(part);
    return { ...part, start: { ...part.start, x: pull(0, part.start.x, x, wide), y: pull(1, part.start.y, y, deep) } };
  }, (part) => part);
  return settled(next, id);
}

/** Something in the way has one place, never an area. */
const stays = (scene: SceneFile, id: string) => { const part = find(scene, id); return part !== undefined && "fixed" in part && part.fixed === true; };
export function withArea(scene: SceneFile, id: string, area: boolean): SceneFile {
  if (stays(scene, id)) return scene;
  const change = (span: Span): Span => (area ? [tidy(mid(span) - NEW_AREA), tidy(mid(span) + NEW_AREA)] : mid(span));
  const next = edit(scene, id, (part) => ({ ...part, start: { ...part.start, x: change(part.start.x), y: change(part.start.y) } }), (part) => part);
  const [x, y] = where(next, id)!;
  return place(next, id, x, y);
}

const round = (degrees: number) => { const turn = (((degrees + 180) % 360) + 360) % 360 - 180; return turn === -180 ? 180 : turn; };
/** Turn it further. Something that may lie in any direction has none to change. */
export function turn(scene: SceneFile, id: string, by: number): SceneFile {
  const next = edit(scene, id, (part) => (typeof part.start.turn === "number" ? { ...part, start: { ...part.start, turn: round(part.start.turn + by) } } : part),
    (part) => ({ ...part, turn: round(part.turn + by) }));
  return settled(next, id);
}
/** On the table again after its form changed. */
const settled = (scene: SceneFile, id: string) => { const at = where(scene, id); return at ? kept(scene, id, at) : scene; };
/** Only moved when it hangs over the edge: a place that was typed need not be in steps of 5 mm. */
function kept(scene: SceneFile, id: string, at: [number, number]): SceneFile {
  const part = find(scene, id)!;
  const reach = covers(part);
  const area = "inner" in part ? [0, 0] : [half(part.start.x), half(part.start.y)];
  const inside = at.every((value, axis) => {
    const [from, to] = room(scene, axis as 0 | 1, reach[axis]!);
    return value - area[axis]! >= from - 1e-9 && value + area[axis]! <= to + 1e-9;
  });
  return inside ? scene : place(scene, id, ...at);
}

/** Change fields of one part; it stays on the table. */
export function change(scene: SceneFile, id: string, to: Partial<Omit<ThingPart, "id" | "shape">> & Partial<Omit<ContainerPart, "id" | "shape">>): SceneFile {
  return settled(edit(scene, id, (part) => ({ ...part, ...to }), (part) => ({ ...part, ...to })), id);
}
const THINNEST = 0.001; // of a part: `Piece` in armlab/sim/scenefile.py
/** Something made of parts, as a whole larger or smaller: `longest` is its longest side then. Nothing changes where the agent would refuse it. */
export function scaled(scene: SceneFile, id: string, longest: number): SceneFile {
  const part = find(scene, id);
  if (!part || "inner" in part || !part.parts) return scene;
  const size = sizeOf(part);
  const by = longest / Math.max(...size);
  const [low, high] = bounds(part.parts.flatMap(solidsOf));
  const long = (value: number) => Math.round(value * by * 1e5) / 1e5 + 0;
  const all = (values: Size) => values.map(long) as Size;
  const parts = part.parts.map((one) => ({ ...one, size: all(one.size), at: all(one.at.map((value, axis) => value - (low[axis]! + high[axis]!) / 2) as Size), ...(one.wall === undefined ? {} : { wall: long(one.wall) }) }));
  const thin = parts.some((one) => Math.min(...one.size, one.wall ?? 1) < THINNEST);
  const made = sizeOf({ shape: part.shape, parts });
  if (longest <= LARGEST && Math.max(...made) > LARGEST) return scaled(scene, id, longest - 1e-4); // rounded up
  return longest > LARGEST || Math.min(...made) < SMALLEST || thin ? scene : change(scene, id, { parts });
}
/** Something in the way: it stays where it is. What the arm moves cannot. */
export function withFixed(scene: SceneFile, id: string, fixed: boolean): SceneFile {
  if (fixed && scene.task.put === id) return scene;
  const still = ({ x, y, turn }: ThingPart["start"]) => ({ x: mid(x), y: mid(y), turn: mid(turn) });
  return edit(scene, id, (part) => {
    const next: ThingPart = { ...part, fixed: true, start: still(part.start) };
    if (!fixed) { next.start = part.start; delete next.fixed; }
    return next;
  }, (part) => part);
}
export function withTable(scene: SceneFile, to: Partial<SceneFile["table"]>): SceneFile {
  const next = { ...scene, table: { ...scene.table, ...to } };
  return [...scene.objects, ...scene.containers].reduce((made, { id }) => settled(made, id), next);
}

/** Whether nothing else is within `room` of a part of that size there. */
export function free(scene: SceneFile, x: number, y: number, reach: number, but = ""): boolean {
  if (Math.hypot(x, y) < ARM.room + reach) return false;
  return [...scene.objects, ...scene.containers].every((part) => {
    if (part.id === but) return true;
    const [px, py] = where(scene, part.id)!;
    const [wide, deep] = covers(part);
    const [ax, ay] = "inner" in part ? [0, 0] : [half(part.start.x), half(part.start.y)];
    return Math.abs(x - px) > wide + ax + reach || Math.abs(y - py) > deep + ay + reach;
  });
}
function freeName(scene: SceneFile, wanted: string) {
  for (let n = 1; ; n++) { const id = n === 1 ? wanted : `${wanted}-${n}`; if (!find(scene, id)) return id; }
}
/** Something new where there is room for it, near the arm if possible. Null: the scene is full. */
export function add(scene: SceneFile, shape: ObjectShape | ContainerShape): { scene: SceneFile; id: string } | null {
  const into = isContainer(shape);
  if ((into ? scene.containers : scene.objects).length >= MOST_PARTS) return null;
  const id = freeName(scene, NAMES[shape]);
  const part = into
    ? { id, shape, inner: [...CONTAINERS[shape].inner], height: CONTAINERS[shape].height, at: [0.2, 0], turn: 0, color: CONTAINERS[shape].color } as ContainerPart
    : { id, shape, size: [...OBJECTS[shape].size], mass: OBJECTS[shape].mass, color: OBJECTS[shape].color, start: { x: 0.2, y: 0, turn: 0 } } as ThingPart;
  const reach = Math.max(...covers(part));
  const next = into ? { ...scene, containers: [...scene.containers, part as ContainerPart] } : { ...scene, objects: [...scene.objects, part as ThingPart] };
  let spot: [number, number] = [0.2, 0];
  for (const room of [reach + APART, reach + STEP]) {
    for (let far = 0.15; far <= 0.6; far += 0.03) {
      for (let n = 0; n < 24; n++) {
        const angle = Math.ceil(n / 2) * (n % 2 ? 1 : -1) * (Math.PI / 24) * 1.6;
        const at: [number, number] = [snap(ARM.x + far * Math.cos(angle)), snap(far * Math.sin(angle))];
        const inside = at.every((value, axis) => value === onTable(scene, axis as 0 | 1, value, reach));
        if (inside && free(scene, ...at, room)) return { scene: place(next, id, ...at), id };
      }
    }
    spot = [0.2, 0];
  }
  return { scene: place(next, id, ...spot), id };
}

/** The scene with another task; its sentence follows unless the person wrote their own. */
export function withTask(scene: SceneFile, put: string, into: string): SceneFile {
  const { task } = scene;
  return { ...scene, task: { put, in: into, text: task.text === sentence(task.put, task.in) ? sentence(put, into) : task.text } };
}
/** Null: something must be left to move, and something to move it into. */
export function remove(scene: SceneFile, id: string): SceneFile | null {
  const objects = scene.objects.filter((part) => part.id !== id);
  const containers = scene.containers.filter((part) => part.id !== id);
  const free = objects.filter(({ fixed }) => !fixed);
  if (!free.length || !containers.length) return null;
  const { put, in: into } = scene.task;
  return withTask({ ...scene, objects, containers }, same(objects, put) ? put : free[0]!.id, same(containers, into) ? into : containers[0]!.id);
}
export function nameProblem(scene: SceneFile, id: string, name: string): "letters" | "taken" | null {
  return !ID.test(name) ? "letters" : name !== id && find(scene, name) ? "taken" : null;
}
export function rename(scene: SceneFile, id: string, name: string): SceneFile {
  const { put, in: into } = scene.task;
  return withTask(edit(scene, id, (part) => ({ ...part, id: name }), (part) => ({ ...part, id: name })), put === id ? name : put, into === id ? name : into);
}

/** Whether the arm hardly gets there: a quick look, the check says it for sure. */
export function farAway(scene: SceneFile, id: string): boolean {
  const part = find(scene, id);
  if (!part || ("fixed" in part && part.fixed)) return false;
  const xs = "inner" in part ? [part.at[0]] : [part.start.x].flat();
  const ys = "inner" in part ? [part.at[1]] : [part.start.y].flat();
  return xs.some((x) => ys.some((y) => { const far = Math.hypot(x - ARM.x, y); return far > FARTHEST || far < NEAREST; }));
}

/** A name for the file, from the title: a-z, 0-9 and -, and none of `taken`. */
export function fileName(title: string, taken: string[]): string {
  const plain = title.toLowerCase().replaceAll("ı", "i").normalize("NFD").replace(/\p{M}/gu, "");
  let wanted = plain.replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "") || "scene";
  if (/^(con|prn|aux|nul|(com|lpt)\d)$/.test(wanted)) wanted = `scene-${wanted}`; // Windows has devices with these names
  for (let n = 1; ; n++) {
    const end = n === 1 ? "" : `-${n}`;
    const name = wanted.slice(0, 40 - end.length).replace(/-+$/, "") + end;
    if (!taken.includes(name)) return name;
  }
}

/** Every kind of task that the arm can do, with a place for both things that fits. */
export function newScene(shape: ObjectShape, into: ContainerShape, look: string, material: SceneFile["table"]["material"]): SceneFile {
  const [thing, holder] = [OBJECTS[shape], CONTAINERS[into]];
  const [put, target] = [NAMES[shape], NAMES[into]];
  const wide = shape === "pencil" && into !== "cup" ? 0.16 : 0; // lying down it needs the room
  return {
    version: 1, title: `${NAMES[shape][0]!.toUpperCase()}${put.slice(1)} in the ${target}`, look, table: { size: [0.9, 0.9], material },
    objects: [{ id: put, shape, size: [...thing.size] as Size, mass: thing.mass, color: thing.color, start: { x: [0.15, 0.25], y: [-0.13, 0.01], turn: [-180, 180] } }],
    containers: [{ id: target, shape: into, inner: holder.inner.map((side) => Math.max(side, wide)) as [number, number], height: holder.height, at: [0.18, 0.17], turn: 0, color: holder.color }],
    task: { put, in: target, text: sentence(put, target) },
    cameras: { scene: { from: "behind" } },
  };
}
/** Put the middle exactly there, as it was typed; back on the table if it hangs over its edge. */
export const typed = (scene: SceneFile, id: string, x: number, y: number) => settled(edit(scene, id,
  (part) => ({ ...part, start: { ...part.start, x: spread(x, part.start.x), y: spread(y, part.start.y) } }), (part) => ({ ...part, at: [x, y] })), id);
/** Change the size of a start area around its middle. */
export const areaSize = (scene: SceneFile, id: string, x: number, y: number) => (stays(scene, id) ? scene : settled(edit(scene, id, (part) => {
  const across = (span: Span, side: number): Span => [tidy(mid(span) - side / 2), tidy(mid(span) + side / 2)];
  return { ...part, start: { ...part.start, x: across(part.start.x, x), y: across(part.start.y, y) } };
}, (part) => part), id));
/** Why the agent would not store it. */
export const unfinished = (scene: SceneFile): "title" | "task" | null => (!scene.title.trim() ? "title" : !scene.task.text.trim() ? "task" : null);
