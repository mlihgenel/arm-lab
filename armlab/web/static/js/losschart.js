"use strict";
// The loss chart of one training: draws what lossplot.js works out. `row` returns
// {id, points, spacing, first, last, bad}. Its keys never reach the recording: see onKey.

const lossChart = (row, chosen = {}) => ({ // chosen.step: apart, or a choice would draw all again
  width: 600, height: 200, scale: "log",
  chart: null,
  shown: [], // the points that can be drawn
  hit: null, // the point under the pointer or chosen with the keys
  watch: null,
  init() {
    this.watch = new ResizeObserver(([entry]) => {
      if (entry.contentRect.width) this.width = Math.round(entry.contentRect.width);
    });
    this.watch.observe(this.$refs.plot);
  },
  destroy() { this.watch.disconnect(); },
  // Runs again when the points, the width or the scale change. The chosen step stays chosen.
  redraw() {
    const { points, spacing, first, last } = row();
    const { width, height, scale } = this;
    this.chart = lossPlot(points, { width, height, scale, spacing, first, last });
    this.shown = lossDrawable(points, first, last);
    const still = this.shown.find((p) => p.step === chosen.step);
    this.choose(still ? lossPlotAt([still], this.chart, 0) : null);
  },
  choose(hit) {
    this.hit = hit;
    chosen.step = hit?.step;
  },
  noLog() { return this.scale === "log" && this.chart?.scale === "linear"; },
  grid() {
    const plot = this.chart?.plot;
    return plot ? this.chart.yTicks.map((t) => `M${plot.left} ${t.y}H${plot.right}`).join("") : "";
  },
  // Lines without a length: their round ends are the dots.
  marks(at) { return [at || []].flat().map(({ x, y }) => `M${x} ${y}h0`).join(""); },
  point(ev) {
    const left = this.$refs.plot.getBoundingClientRect().left;
    this.choose(lossPlotAt(this.shown, this.chart, ev.clientX - left));
  },
  index() {
    const step = (this.hit || this.chart?.end)?.step;
    return Math.max(0, this.shown.findIndex((p) => p.step === step));
  },
  key(ev) {
    if (ev.altKey || ev.ctrlKey || ev.metaKey) return; // the browser's own, such as Alt+Left
    const end = this.shown.length - 1, at = this.index(), page = Math.max(1, Math.round(end / 10));
    const to = {
      ArrowLeft: at - 1, ArrowDown: at - 1, ArrowRight: at + 1, ArrowUp: at + 1,
      PageDown: at - page, PageUp: at + page, Home: 0, End: end,
    }[ev.key];
    if (to === undefined || end < 0) return; // Space above all: it is the emergency stop
    ev.preventDefault();
    this.choose(lossPlotAt([this.shown[Math.min(end, Math.max(0, to))]], this.chart, 0));
  },
  stepLabel: (step) => (step >= 1000 ? `${step / 1000}k` : String(step)),
  lossLabel: (loss) => (String(loss).length > 6 ? loss.toExponential() : String(loss)).replace("+", ""),
  readout() {
    const p = this.hit || this.chart?.end;
    return p ? T.lossAt(p.step, Number(p.loss.toPrecision(3))) : "";
  },
  summary() {
    if (!this.chart) return "";
    const losses = this.shown.map((p) => p.loss);
    return T.lossSummary(losses[0], losses.at(-1), Math.min(...losses), row().bad || 0);
  },
});
