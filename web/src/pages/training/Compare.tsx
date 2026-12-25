import { useEffect, useMemo, useState } from "react";
import { loadModels, useModels } from "../../state/models";
import { usePanel } from "../../state/panel";
import { COMPARE, useReadMetrics, useTraining, type Run } from "../../state/training";
import { differences, elapsed } from "../../state/trainingRules";
import { text } from "../../text/en";
import { Segmented } from "../../ui";
import { MetricChart, type Named } from "./MetricChart";
import css from "./Training.module.css";

const words = text.training;
const HOURS_FROM_S = 3 * 3600;

/** Two to four trainings over each other. Every line keeps its own points; none are made up between them. */
export function Compare({ ids }: { ids: string[] }) {
  const all = useTraining((training) => training.runs);
  const runs = useMemo(() => [...new Set(ids)].map((id) => all.find((run) => run.id === id)).filter((run) => run !== undefined), [ids, all]);
  if (runs.length < COMPARE[0] || runs.length > COMPARE[1]) return <p className={css.empty}>{words.compare.few}</p>;
  return <Compared runs={runs} />;
}
function Compared({ runs }: { runs: Run[] }) {
  useReadMetrics(runs);
  const metrics = useTraining((training) => training.metrics);
  const failed = useTraining((training) => training.metricsFailed);
  const link = usePanel((panel) => panel.link);
  const rows = useModels((models) => models.rows);
  const [axis, setAxis] = useState<"steps" | "time">("steps");
  useEffect(() => { if (link === "open") void loadModels(); }, [link]);
  const names = runs.map((run, i) => (runs.some((other, n) => n !== i && other.dataset === run.dataset) ? `${run.dataset} (${run.id.slice(0, 6)})` : run.dataset));
  const drawn = useMemo(() => {
    const known = runs.map(({ id }) => metrics[id]);
    const seconds = Math.max(0, ...known.map((one) => (one?.points.length ? one.points.at(-1)!.time - one.points[0]!.time : 0)));
    const by = seconds >= HOURS_FROM_S ? 3600 : 60;
    const curves = known.map((one): Named["points"] => (!one ? [] : axis === "steps" ? one.points.map(({ step, loss }) => ({ step, x: step, y: loss })) : elapsed(one).map(({ step, x, loss }) => ({ step, x: x / by, y: loss }))));
    return {
      curves, spacing: known.map((one) => one?.spacing ?? 0), unit: axis === "steps" ? words.charts.steps : by === 3600 ? words.charts.hours : words.charts.minutes,
      first: axis === "steps" ? Math.min(...runs.map((run) => run.base_step)) : 0, last: axis === "steps" ? Math.max(...runs.map((run) => run.steps)) : seconds / by,
    };
  }, [runs, metrics, axis]);
  const label = names.join("\n");
  const curves = useMemo(() => drawn.curves.map((points, i): Named => ({ name: label.split("\n")[i]!, points, spacing: drawn.spacing[i]! })), [drawn, label]);
  const differs = differences(runs);
  const tries = (target: "real" | "sim") => runs.map(({ id }) => rows?.find((row) => row.id === id)?.tries.filter((one) => one.target === target) ?? []);
  const results = (["real", "sim"] as const).map((target) => ({ target, cells: tries(target) })).filter(({ cells }) => cells.some((cell) => cell.length));
  return (
    <article className={css.panel}>
      <header className={css.line}><h2>{words.compare.title}</h2>
        <span className={css.end}><Segmented label={words.compare.axis} value={axis} onChange={setAxis} options={[{ value: "steps", label: words.compare.steps }, { value: "time", label: words.compare.time }]} /></span></header>
      <MetricChart title={words.charts.loss} curves={curves} first={drawn.first} last={drawn.last} unit={drawn.unit} notes={[words.health.note]} />
      {runs.some(({ id }) => failed[id]) && <p className={css.bad} role="status">{words.charts.failed}</p>}
      <section className={css.section}>
        <h3>{words.compare.differs}</h3>
        {differs.length ? <Table label={words.compare.differs} names={names} rows={differs.map(({ label: name, values }) => [name, values])} /> : <p className={css.hint}>{words.compare.same}</p>}
      </section>
      <section className={css.section}>
        <h3>{words.compare.results}</h3>
        {results.length ? <Table label={words.compare.results} names={names} rows={results.map(({ target, cells }) => [text.run.scores[target]!,
          cells.map((cell) => (cell.length ? words.compare.result(cell.filter(({ worked }) => worked).length, cell.length) : words.none))])} /> : <p className={css.hint}>{words.model.noTries}</p>}
      </section>
    </article>
  );
}
function Table({ label, names, rows }: { label: string; names: string[]; rows: [string, string[]][] }) {
  return (
    <div className={css.scroll}><table aria-label={label} className={css.table}>
      <thead><tr><td />{names.map((name, i) => <th key={i} scope="col">{name}</th>)}</tr></thead>
      <tbody>{rows.map(([name, values]) => <tr key={name}><th scope="row">{name}</th>{values.map((value, i) => <td key={i}>{value}</td>)}</tr>)}</tbody>
    </table></div>
  );
}
