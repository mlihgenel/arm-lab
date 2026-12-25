// The numbers behind a line chart of trainings: paths, ticks and the point under the pointer. No DOM, no words.
export interface Point { step: number; x: number; y: number | null }
/** `spacing`: the usual distance of two points in steps. No line joins points further apart. */
export interface Curve { points: Point[]; spacing: number }
export interface At { step: number; x: number; y: number; px: number; py: number }
export interface Line { path: string; dots: At[]; at: At[]; gap: boolean }
export type Scale = "log" | "linear";
interface Tick { value: number; at: number }
export interface Drawn { scale: Scale; plot: { left: number; top: number; right: number; bottom: number }; lines: Line[]; xTicks: Tick[]; yTicks: Tick[] }

const MARGIN = { left: 52, top: 10, right: 16, bottom: 26 }; // room for the axis labels
const [X_TICKS, Y_TICKS] = [6, 7];
// The numbers are 32-bit. One beyond that is as broken as NaN, and its axis would have no end.
const [MOST, LEAST] = [3.5e38, 1e-45];
export const isNumber = (y: number | null): y is number => typeof y === "number" && Number.isFinite(y) && Math.abs(y) <= MOST && (y === 0 || Math.abs(y) >= LEAST);

/** Multiples of 1, 2 or 5 times a power of ten: at most `most`. */
export function evenTicks(low: number, high: number, most: number, whole = false): number[] {
  if (!(high > low)) return [low];
  for (let power = Math.floor(Math.log10((high - low) / most)); ; power++) {
    for (const digit of [1, 2, 5]) {
      const by = Number(`${digit}e${power}`);
      if (whole && by < 1) continue;
      const [start, end] = [Math.ceil(low / by - 1e-9), Math.floor(high / by + 1e-9)]; // 0.3 / 0.1 is below 3
      if (end - start >= most) continue;
      // toPrecision: 3 * 0.1 is 0.30000000000000004
      return Array.from({ length: end - start + 1 }, (_, i) => Number(((start + i) * by).toPrecision(12)));
    }
  }
}
/** 1, 2, 5, 10, …; only powers of ten when that is too many; even steps within a narrow range. */
export function logTicks(low: number, high: number, most: number): number[] {
  const powers: number[] = [];
  for (let k = Math.floor(Math.log10(low)); k <= Math.log10(high); k++) powers.push(k);
  const inside = (value: number) => value >= low && value <= high;
  const fine = powers.flatMap((k) => [1, 2, 5].map((digit) => Number(`${digit}e${k}`))).filter(inside);
  if (fine.length < 2) return evenTicks(low, high, most);
  if (fine.length <= most) return fine;
  const tens = powers.map((k) => Number(`1e${k}`)).filter(inside);
  const every = Math.ceil(tens.length / most);
  return tens.filter((_, i) => i % every === 0);
}
function rangeOf(values: number[], scale: Scale): [number, number] {
  let [low, high] = [Infinity, -Infinity];
  for (const value of values) { low = Math.min(low, value); high = Math.max(high, value); }
  const flat = high - low <= 1e-9 * Math.abs(high);
  if (scale === "log") {
    const room = flat ? 2 : (high / low) ** 0.05;
    return [low / room, high * room];
  }
  const room = flat ? Math.abs(high) / 2 || 1 : (high - low) * 0.05;
  return [low >= 0 ? Math.max(0, low - room) : low - room, high + room];
}

/** Lines over one scale. `first`..`last`: the horizontal axis; one that still runs leaves room on the right. */
export function plot(curves: Curve[], { width, height, first, last, scale = "log" }: { width: number; height: number; first: number; last: number; scale?: Scale }): Drawn | null {
  const inRange = curves.map(({ points }) => points.filter(({ x }) => x >= first && x <= last));
  const values = inRange.flat().map(({ y }) => y).filter(isNumber);
  if (!values.length) return null;
  const used = scale === "log" && values.every((value) => value > 0) ? "log" : "linear";
  const of = used === "log" ? Math.log10 : (value: number) => value;
  const range = rangeOf(values, used);
  const [low, high] = [of(range[0]), of(range[1])];
  const area = { left: MARGIN.left, top: MARGIN.top, right: Math.max(MARGIN.left + 1, width - MARGIN.right), bottom: height - MARGIN.bottom };
  const round = (value: number) => Math.round(value * 10) / 10;
  const px = (x: number) => round(area.left + (last > first ? (x - first) / (last - first) : 0) * (area.right - area.left));
  const py = (y: number) => round(area.bottom - ((of(y) - low) / (high - low)) * (area.bottom - area.top));
  const lines = inRange.map((points, i): Line => {
    const at: At[] = [];
    const starts: boolean[] = []; // a lost log line leaves a distance, a broken number leaves its step
    let [broken, gap] = [true, false];
    for (const { step, x, y } of points) {
      if (!isNumber(y)) { broken = true; continue; }
      const far = at.length > 0 && step - at.at(-1)!.step > curves[i]!.spacing;
      gap ||= far && !broken;
      starts.push(broken || far);
      at.push({ step, x, y, px: px(x), py: py(y) });
      broken = false;
    }
    const alone = (n: number) => starts[n]! && (starts[n + 1] ?? true);
    const path = at.map((p, n) => (alone(n) ? "" : `${starts[n] ? "M" : "L"}${p.px} ${p.py}`)).join("");
    return { path, dots: at.filter((_, n) => alone(n)), at, gap };
  });
  return {
    scale: used, plot: area, lines,
    xTicks: evenTicks(first, last, X_TICKS, true).map((value) => ({ value, at: px(value) })),
    yTicks: (used === "log" ? logTicks : evenTicks)(range[0], range[1], Y_TICKS).map((value) => ({ value, at: py(value) })),
  };
}
/** The drawn point nearest to the pointer, or none when it is further than `within` pixels. */
export function nearest(at: At[], px: number, within = Infinity): At | null {
  let best: At | null = null;
  for (const point of at) if (!best || Math.abs(point.px - px) < Math.abs(best.px - px)) best = point;
  return best && Math.abs(best.px - px) <= within ? best : null;
}
