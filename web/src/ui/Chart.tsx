import { useMemo, type PointerEvent } from "react";
import css from "./Chart.module.css";

export interface Series { name: string; tone: "ink" | "accent"; values: (number | null)[] }
interface Props {
  title: string; unit?: string; x: number[]; series: Series[];
  now?: string[]; // what each line says at the cursor
  cursor?: number; onCursor?: (x: number) => void;
  least?: number; // less movement than this is drawn as standing still
  digits?: number; // of the scale
  floor?: number; // the values never go below this, nor does the scale
}

function scaleOf(series: Series[], least: number, floor: number) {
  let [low, high] = [Infinity, -Infinity];
  for (const { values } of series) for (const value of values) if (value !== null) { low = Math.min(low, value); high = Math.max(high, value); }
  if (low > high) return null;
  const room = Math.max(0, least - (high - low)) / 2;
  const under = Math.min(room, Math.max(0, low - floor));
  return { low: low - under, high: high + 2 * room - under };
}
function draw(x: number[], values: (number | null)[], { low, high }: { low: number; high: number }) {
  const [first, last] = [x[0]!, x.at(-1)!];
  let path = "";
  values.forEach((value, i) => {
    if (value === null) return;
    const starts = i === 0 || values[i - 1] === null;
    const alone = starts && (values[i + 1] ?? null) === null;
    path += `${starts ? "M" : "L"}${(((x[i]! - first) / (last - first || 1)) * 100).toFixed(2)} ${(100 - ((value - low) / (high - low)) * 100).toFixed(2)}${alone ? "h0" : ""}`;
  });
  return path;
}

/** Lines over one scale. The cursor can be moved from outside; a press on the plot tells where. */
export function Chart({ title, unit = "", x, series, now, cursor, onCursor, least = 2, digits = 0, floor = -Infinity }: Props) {
  const scale = useMemo(() => scaleOf(series, least, floor), [series, least, floor]);
  const paths = useMemo(() => series.map(({ values }) => (scale ? draw(x, values, scale) : "")), [x, series, scale]);
  const [first, last] = [x[0] ?? 0, x.at(-1) ?? 0];
  const tell = (event: PointerEvent<HTMLElement>) => {
    const { left, width } = event.currentTarget.getBoundingClientRect();
    onCursor?.(first + Math.min(1, Math.max(0, (event.clientX - left) / (width || 1))) * (last - first));
  };
  const label = (value: number) => `${Number(value.toFixed(digits))}${unit}`;
  return (
    <figure aria-label={title} className={css.chart}>
      <figcaption className={css.head}><span className={css.title}>{title}</span>
        <span className={css.values}>{now && series.map(({ name, tone }, i) => <span key={name} title={name}><i className={css.key} data-tone={tone} aria-hidden /><span className="visually-hidden">{name}</span>{now[i]}</span>)}</span>
      </figcaption>
      <div className={css.body}>
      <div className={css.scale}>{scale && <><span>{label(scale.high)}</span><span>{label(scale.low)}</span></>}</div>
      <div data-plot className={css.plot}
        onPointerDown={(event) => { if (event.button) return; event.currentTarget.setPointerCapture?.(event.pointerId); tell(event); }}
        onPointerMove={(event) => { if (event.buttons & 1) tell(event); }}>
        <svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden>{series.map(({ name, tone }, i) => <path key={name} data-tone={tone} d={paths[i]} />)}</svg>
        {cursor !== undefined && <span className={css.cursor} data-cursor={cursor.toFixed(3)} style={{ left: `${(((cursor - first) / (last - first || 1)) * 100).toFixed(3)}%` }} />}
      </div>
      </div>
    </figure>
  );
}
