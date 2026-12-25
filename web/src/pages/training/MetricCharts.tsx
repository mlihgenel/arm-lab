import { useMemo, useState } from "react";
import type { Metrics } from "../../state/training";
import { shareOf, steady } from "../../state/trainingRules";
import { text } from "../../text/en";
import { Field } from "../../ui";
import { MetricChart, short, type Named } from "./MetricChart";
import { isNumber, plot } from "./plot";
import css from "./Training.module.css";

const words = text.training.charts;
const KEYS = ["l1", "grad", "lr", "rate", "share", "step_s", "mem_gb"] as const;
type Key = (typeof KEYS)[number];
const LOG: Key[] = ["l1", "grad"];

function seriesOf({ points, more, spacing }: Metrics, key: Key): Named {
  const rows = key === "l1" || key === "lr" ? points.map((point) => ({ step: point.step, y: point[key] }))
    : more.map((row) => { const share = key === "share" ? shareOf(row) : row[key]; return { step: row.step, y: key === "share" && share !== null ? 100 * share : share }; });
  // What was not printed leaves a distance, and so a gap when it is long.
  return { name: words.names[key], spacing, points: rows.filter(({ y }) => y !== null).map(({ step, y }) => ({ step, x: step, y })) };
}
const said = (curve: Named) => {
  const values = curve.points.map(({ y }) => y).filter(isNumber);
  return values.length ? words.summary(short(values[0]!), short(values.at(-1)!), short(values.reduce((low, value) => Math.min(low, value)))) : "";
};

/** The loss, and beside it one more metric of those that this training printed. */
export function MetricCharts({ metrics }: { metrics: Metrics }) {
  const { points, spacing, first, steps, bad } = metrics;
  const [second, setSecond] = useState<Key | "">("");
  const loss = useMemo(() => [{ name: words.loss, spacing, points: points.map(({ step, loss: y }) => ({ step, x: step, y })) }], [points, spacing]);
  const rest = useMemo(() => new Map(KEYS.map((key) => [key, seriesOf(metrics, key)])), [metrics]);
  const lr = steady(points.map((point) => point.lr));
  const there = KEYS.filter((key) => rest.get(key)!.points.length && !(key === "lr" && lr !== null));
  const shown = there.find((key) => key === second);
  const other = useMemo(() => (second ? [rest.get(second)!] : []), [rest, second]);
  const gap = useMemo(() => plot(loss, { width: 600, height: 240, first, last: steps })?.lines[0]!.gap, [loss, first, steps]);
  const notes = [said(loss[0]!), bad ? words.bad(bad) : "", gap ? words.missing : ""].filter(Boolean);
  return (
    <div className={css.section}>
      <div className={shown ? css.charts : undefined}>
        <MetricChart title={words.loss} curves={loss} first={first} last={steps} unit={words.steps} notes={notes} />
        {shown && <MetricChart key={shown} title={words.names[shown]} curves={other} first={first} last={steps} unit={words.steps} scale={LOG.includes(shown) ? "log" : "linear"} notes={[said(other[0]!)]} />}
      </div>
      {there.length > 0 && (
        <Field label={words.second}>
          <select value={shown ?? ""} onChange={({ target }) => setSecond(target.value as Key | "")}>
            <option value="">{words.none}</option>
            {there.map((key) => <option key={key} value={key}>{words.names[key]}</option>)}
          </select>
        </Field>
      )}
      {lr !== null && <p className={css.hint}>{words.lrSteady(short(lr))}</p>}
    </div>
  );
}
