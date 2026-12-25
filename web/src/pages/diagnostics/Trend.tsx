import { useMemo } from "react";
import { seriesOf, spanOf, useMeasure } from "../../state/measure";
import { text } from "../../text/en";
import { Chart } from "../../ui";
import css from "./Diagnostics.module.css";

const words = text.diagnostics;
interface Props { name: string; title: string; value: number | null | undefined; unit: string; digits?: number; least?: number; note?: string; tone?: "warn" | "stop" | null; levels?: Record<string, string> }
export const show = (value: number | null | undefined, unit = "", digits = 1) =>
  (typeof value === "number" && Number.isFinite(value) ? `${Number(value.toFixed(digits))}${unit}` : words.none);

/** One measurement: what it is now, and its last ten minutes. */
export function Trend({ name, title, value, unit, digits = 0, least, note, tone, levels = words.levels }: Props) {
  const now = useMeasure((measure) => measure.now);
  const { x, values } = useMemo(() => seriesOf(name, now, spanOf(now)), [name, now]);
  return (
    <div className={css.trend}>
      <p className={css.value} data-tone={tone ?? undefined}>{show(value, unit, digits)}{tone && <span className={css.level}>{levels[tone]}</span>}</p>
      <Chart title={title} digits={digits} least={least} floor={0} x={x} series={[{ name: title, tone: "ink", values }]} />
      {note && <p className={css.hint}>{note}</p>}
    </div>
  );
}
/** Said once for all charts of a part. */
export function Span() {
  const now = useMeasure((measure) => measure.now);
  return <p className={css.hint}>{words.charts(spanOf(now) / 60)}</p>;
}
export function Facts({ rows }: { rows: [string, string][] }) {
  return <dl className={css.facts}>{rows.map(([name, value]) => <div key={name}><dt>{name}</dt><dd>{value}</dd></div>)}</dl>;
}
