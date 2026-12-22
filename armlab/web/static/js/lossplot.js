"use strict";
// The numbers behind the chart of a training's loss: path, ticks and the point under the pointer.
// Pure: no DOM and no text. The panel draws the result as SVG.

const LOSS_MARGIN = { left: 52, top: 10, right: 26, bottom: 26 }; // room for the axis labels
const LOSS_Y_TICKS = 5;
const LOSS_X_TICKS = 6;

// Losses are 32-bit numbers. One beyond that is as broken as NaN, and its axis would have no end.
const LOSS_MOST = 3.5e38, LOSS_LEAST = 1e-45;

// The points on the step axis, and those of them that can be drawn.
function lossInRange(points, first, last) {
  return points.filter((p) => p.step >= first && p.step <= last);
}
const lossIsNumber = ({ loss }) => Number.isFinite(loss) && Math.abs(loss) <= LOSS_MOST &&
  (loss === 0 || Math.abs(loss) >= LOSS_LEAST);
function lossDrawable(points, first, last) {
  return lossInRange(points, first, last).filter(lossIsNumber);
}

// Multiples of 1, 2 or 5 times a power of ten: at most `most` of them, and at least two unless
// the range is empty or `whole` numbers are too coarse for it.
function lossEvenTicks(low, high, most, whole = false) {
  if (!(high > low)) return [low];
  for (let power = Math.floor(Math.log10((high - low) / most)); ; power++) {
    for (const digit of [1, 2, 5]) {
      const by = Number(`${digit}e${power}`);
      if (whole && by < 1) continue;
      const start = Math.ceil(low / by), end = Math.floor(high / by);
      if (end - start >= most) continue;
      // toPrecision: 3 * 0.1 is 0.30000000000000004
      return Array.from({ length: end - start + 1 }, (_, i) => Number(((start + i) * by).toPrecision(12)));
    }
  }
}

// 1, 2, 5, 10, ...; only powers of ten when that is too many; even steps within a narrow range.
function lossLogTicks(low, high, most) {
  const powers = [];
  for (let k = Math.floor(Math.log10(low)); k <= Math.log10(high); k++) powers.push(k);
  const inside = (v) => v >= low && v <= high;
  const fine = powers.flatMap((k) => [1, 2, 5].map((digit) => Number(`${digit}e${k}`))).filter(inside);
  if (fine.length < 2) return lossEvenTicks(low, high, most);
  if (fine.length <= most) return fine;
  const tens = powers.map((k) => Number(`1e${k}`)).filter(inside);
  const every = Math.ceil(tens.length / most);
  return tens.filter((_, i) => i % every === 0);
}

// The lowest and highest value of the loss axis, a little beyond the data.
function lossRange(losses, scale) {
  const low = Math.min(...losses), high = Math.max(...losses);
  const flat = high - low <= 1e-9 * Math.abs(high);
  if (scale === "log") {
    const room = flat ? 2 : (high / low) ** 0.05;
    return { low: low / room, high: high * room };
  }
  const room = flat ? Math.abs(high) / 2 || 1 : (high - low) * 0.05;
  return { low: low >= 0 ? Math.max(0, low - room) : low - room, high: high + room };
}

// Step -> x and loss -> y of a drawn chart.
function lossPlace({ plot, scale, range }) {
  const of = scale === "log" ? Math.log10 : (v) => v;
  const low = of(range.low), high = of(range.high), steps = range.last - range.first;
  const round = (v) => Math.round(v * 10) / 10;
  return {
    x: (step) => round(plot.left + (steps > 0 ? (step - range.first) / steps : 0) * (plot.right - plot.left)),
    y: (loss) => round(plot.bottom - (of(loss) - low) / (high - low) * (plot.bottom - plot.top)),
  };
}

// points: [{step, time, loss, l1, lr}] in the order of their steps. A loss that is null was not a number.
// spacing: the usual distance of two points; no line between points further apart.
// first..last: the steps of the whole training, so one that still runs leaves room on the right.
// Returns null when there is nothing to draw. `range` is what lossPlotAt needs.
function lossPlot(points, { width, height, scale = "log", spacing = Infinity, first = 0, last }) {
  const end = last ?? points.at(-1)?.step;
  const shown = lossDrawable(points, first, end);
  if (!shown.length) return null;
  const losses = shown.map((p) => p.loss);
  const used = scale === "log" && losses.every((loss) => loss > 0) ? "log" : "linear";
  const plot = {
    left: LOSS_MARGIN.left, top: LOSS_MARGIN.top,
    right: width - LOSS_MARGIN.right, bottom: height - LOSS_MARGIN.bottom,
  };
  const range = { first, last: end, ...lossRange(losses, used) };
  const place = lossPlace({ plot, scale: used, range });
  const at = shown.map((p) => ({ x: place.x(p.step), y: place.y(p.loss) }));
  // A lost log line leaves a distance, a loss that was not a number leaves its step.
  const bad = lossInRange(points, first, end).filter((p) => !lossIsNumber(p)).map((p) => p.step);
  const joined = (i) => i > 0 && i < shown.length && shown[i].step - shown[i - 1].step <= spacing &&
    !bad.some((step) => step > shown[i - 1].step && step < shown[i].step);
  let path = "";
  const dots = [];
  at.forEach(({ x, y }, i) => {
    if (joined(i)) path += `L${x} ${y}`;
    else if (joined(i + 1)) path += `M${x} ${y}`;
    else dots.push({ x, y });
  });
  const ticks = used === "log" ? lossLogTicks : lossEvenTicks;
  const newest = shown.at(-1);
  return {
    path, dots, plot, range, bad, scale: used,
    xTicks: lossEvenTicks(first, end, LOSS_X_TICKS, true).map((value) => ({ x: place.x(value), value })),
    yTicks: ticks(range.low, range.high, LOSS_Y_TICKS).map((value) => ({ y: place.y(value), value })),
    end: { ...at.at(-1), step: newest.step, loss: newest.loss },
  };
}

// The drawn point nearest to the pointer. `chart` is what lossPlot returned for the same points.
function lossPlotAt(points, chart, x) {
  if (!chart || !Number.isFinite(x)) return null;
  const place = lossPlace(chart);
  let best = null;
  for (const { step, loss, l1 } of lossDrawable(points, chart.range.first, chart.range.last)) {
    const here = place.x(step);
    if (!best || Math.abs(here - x) < Math.abs(best.x - x)) best = { step, loss, l1, x: here, y: place.y(loss) };
  }
  return best;
}
