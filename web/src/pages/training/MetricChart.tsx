import { useEffect, useId, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import { text } from "../../text/en";
import { Segmented } from "../../ui";
import css from "./MetricChart.module.css";
import { nearest, plot, type At, type Curve, type Drawn, type Scale } from "./plot";

export interface Named extends Curve { name: string }
interface Props { title: string; curves: Named[]; first: number; last: number; unit: string; scale?: Scale; notes?: string[] }
const HEIGHT = 240;
const NEAR_PX = 14; // a line without a point near the pointer has no reading there
const words = text.training.charts;

export const short = (value: number) => {
  const rounded = Number(value.toPrecision(3));
  return (String(rounded).length > 6 ? rounded.toExponential() : String(rounded)).replace("+", "");
};
const stepLabel = (step: number) => (step >= 1000 ? `${step / 1000}k` : String(step));

/** Lines of trainings over one scale. The pointer or the arrow keys choose a step to read; Space stays the emergency stop. */
export function MetricChart({ title, curves, first, last, unit, scale: own = "log", notes = [] }: Props) {
  const id = useId();
  const box = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(600);
  const [scale, setScale] = useState<Scale>(own);
  const [chosen, setChosen] = useState<{ x: number; line: number | null } | null>(null);
  useEffect(() => {
    const watch = new ResizeObserver(([entry]) => { if (entry?.contentRect.width) setWidth(Math.round(entry.contentRect.width)); });
    watch.observe(box.current!);
    return () => watch.disconnect();
  }, []);
  const drawn = useMemo(() => plot(curves, { width, height: HEIGHT, first, last, scale }), [curves, width, first, last, scale]);
  const lines = drawn?.lines ?? [];
  const main = Math.max(0, lines.findIndex(({ at }) => at.length)); // the arrow keys go along this one
  const px = drawn && chosen ? drawn.plot.left + ((chosen.x - first) / (last - first || 1)) * (drawn.plot.right - drawn.plot.left) : null;
  const read = (at: At[], i: number): At | null => (px === null ? at.at(-1) ?? null : nearest(at, px, chosen!.line === i || lines.length === 1 ? Infinity : NEAR_PX));
  const hits = lines.map(({ at }, i) => read(at, i));
  const along = lines[main]?.at ?? [];
  const index = hits[main] ? along.indexOf(hits[main]!) : along.length - 1;

  function point(event: PointerEvent<HTMLDivElement>) {
    if (!drawn) return;
    const { left } = event.currentTarget.getBoundingClientRect();
    const share = (event.clientX - left - drawn.plot.left) / (drawn.plot.right - drawn.plot.left);
    setChosen({ x: first + Math.min(1, Math.max(0, share)) * (last - first), line: null });
  }
  function key(event: KeyboardEvent) {
    if (event.altKey || event.ctrlKey || event.metaKey || !along.length) return; // the browser's own, such as Alt+Left
    const end = along.length - 1, page = Math.max(1, Math.round(end / 10));
    const to = { ArrowLeft: index - 1, ArrowDown: index - 1, ArrowRight: index + 1, ArrowUp: index + 1, PageDown: index - page, PageUp: index + page, Home: 0, End: end }[event.key];
    if (to === undefined) return;
    event.preventDefault();
    setChosen({ x: along[Math.min(end, Math.max(0, to))]!.x, line: main });
  }
  const say = (hit: At | null) => (hit ? `${words.at(hit.step)}: ${short(hit.y)}` : words.nothing);
  const spoken = curves.map(({ name }, i) => (curves.length > 1 ? `${name}, ${say(hits[i] ?? null)}` : say(hits[i] ?? null))).join("; ");
  const forced = scale === "log" && drawn?.scale === "linear";
  return (
    <figure aria-label={title} className={css.chart}>
      <figcaption className={css.head}>
        <span className={css.title}>{title}</span>
        {curves.length === 1 && <span className={css.now} aria-hidden>{say(hits[0] ?? null)}</span>}
        <Segmented<Scale> label={words.scale(title)} value={drawn?.scale ?? scale} onChange={setScale} title={forced ? words.noLog : undefined}
          options={[{ value: "log", label: words.log, disabled: forced }, { value: "linear", label: words.linear }]} />
      </figcaption>
      {curves.length > 1 && (
        <ul className={css.legend}>
          {curves.map(({ name }, i) => <li key={i}><svg width="28" height="8" aria-hidden><path d="M1 4H27" data-tone={i} /></svg><span>{name}</span><span className={css.now}>{say(hits[i] ?? null)}</span></li>)}
        </ul>
      )}
      <div ref={box} className={css.plot} tabIndex={0} role="slider" aria-label={title} aria-valuemin={0} aria-valuemax={Math.max(0, along.length - 1)} aria-valuenow={Math.max(0, index)}
        aria-valuetext={spoken} aria-describedby={`${id}-notes`} onPointerMove={point} onPointerDown={point} onPointerLeave={() => setChosen(null)} onBlur={() => setChosen(null)} onKeyDown={key}>
        {drawn && <Lines drawn={drawn} width={width} hits={hits} cross={px} />}
      </div>
      <p className={css.unit}>{unit}</p>
      <div id={`${id}-notes`} className={css.notes}>{notes.map((note) => <p key={note}>{note}</p>)}</div>
    </figure>
  );
}
function Lines({ drawn, width, hits, cross }: { drawn: Drawn; width: number; hits: (At | null)[]; cross: number | null }) {
  const { plot: area, lines, xTicks, yTicks } = drawn;
  return (
    <svg width={width} height={HEIGHT} viewBox={`0 0 ${width} ${HEIGHT}`} aria-hidden>
      {yTicks.map(({ value, at }) => <g key={value}><path className={css.grid} d={`M${area.left} ${at}H${area.right}`} /><text x={area.left - 8} y={at + 4} textAnchor="end">{short(value)}</text></g>)}
      {xTicks.map(({ value, at }) => <text key={value} x={at} y={HEIGHT - 6} textAnchor="middle">{stepLabel(value)}</text>)}
      {cross !== null && <path className={css.cross} d={`M${cross} ${area.top}V${area.bottom}`} />}
      {lines.map(({ path, dots }, i) => <g key={i}>
        {path && <path data-line data-tone={i} d={path} />}
        {dots.map(({ step, px, py }) => <circle key={step} data-tone={i} cx={px} cy={py} r="2.5" />)}
      </g>)}
      {hits.map((hit, i) => hit && <circle key={i} className={css.hit} data-tone={i} cx={hit.px} cy={hit.py} r="4.5" />)}
    </svg>
  );
}
