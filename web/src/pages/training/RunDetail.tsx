import { Square } from "lucide-react";
import { useState } from "react";
import { AskAbout } from "../../chat/AskAbout";
import { useSession } from "../../state/panel";
import { isActive, readLog, stopTraining, useReadMetrics, useTraining, type Metrics, type Run } from "../../state/training";
import { health, isModel, noteOf, originOf, problemOf, progressOf, recentTime, shareOf } from "../../state/trainingRules";
import { text } from "../../text/en";
import { Button, Dialog, Progress, StatusDot } from "../../ui";
import { MetricCharts } from "./MetricCharts";
import { short } from "./MetricChart";
import css from "./Training.module.css";

const words = text.training;
export function Facts({ rows }: { rows: [string, string | number | null, boolean?][] }) {
  return <dl className={css.facts}>{rows.map(([label, value, mono]) => <div key={label}><dt>{label}</dt><dd className={mono ? css.mono : undefined}>{value ?? words.none}</dd></div>)}</dl>;
}
function statsOf({ more }: Metrics): [string, string][] {
  const last = (value: (row: Metrics["more"][number]) => number | null) => more.map(value).findLast((one) => one !== null) ?? null;
  const [epoch, rate, share, memory] = [last((row) => row.epoch), last((row) => row.rate), last(shareOf), last((row) => row.mem_gb)];
  return [
    ...(epoch === null ? [] : [[words.stats.epoch, short(epoch)]]), ...(rate === null ? [] : [[words.stats.rate, short(rate)]]),
    ...(share === null ? [] : [[words.stats.share, `${Math.round(100 * share)}%`]]), ...(memory === null ? [] : [[words.stats.mem_gb, `${short(memory)} GB`]]),
  ] as [string, string][];
}

export function RunDetail({ run }: { run: Run }) {
  useReadMetrics([run]);
  const metrics = useTraining((training) => training.metrics[run.id]);
  const failed = useTraining((training) => training.metricsFailed[run.id]);
  const { operator } = useSession();
  const [asking, setAsking] = useState(false);
  const how = progressOf(run), problem = problemOf(run), active = isActive(run);
  const canStop = active && !["submitting", "submission_unknown"].includes(run.state);
  const stats = metrics ? statsOf(metrics) : [];
  const facts = words.facts;
  return (
    <article className={css.panel}>
      <header className={css.line}>
        <h2>{run.dataset}</h2><StatusDot tone={how.tone} label={words.states[run.state] ?? run.state} />
        <AskAbout message={text.chat.about.training(run.dataset ?? run.output)} />
        {canStop && <span className={css.end}><Button variant="danger" size="s" icon={Square} why={operator ? undefined : words.viewOnly} tucked onClick={() => setAsking(true)}>{words.stop}</Button></span>}
      </header>
      {how.bar ? <Progress value={how.value} label={how.text} /> : <p className={css.big}>{how.text}</p>}
      <p className={css.hint}>{noteOf(run)}</p>
      {problem && <p className={active && !run.loss_broken ? css.warn : css.bad} role="status">{problem}</p>}
      {active && !operator && <p className={css.hint}>{words.viewer}</p>}
      {(isModel(run) || run.checkpoint_step) && <p className={css.line}>
        {run.checkpoint_step && !active && run.state !== "done" ? <span>{words.saved(run.checkpoint_step)}</span> : null}
        {isModel(run) && <a href={`#/training/model/${encodeURIComponent(run.id)}`}>{words.openModel}</a>}</p>}
      <section className={css.section}>
        <h3>{words.health.title}</h3>
        {health(run, metrics).map(({ key, text: told }) => <p key={key} className={key === "broken" ? css.bad : key === "steady" || key === "none" ? undefined : css.warn}>{told}</p>)}
        <p className={css.hint}>{words.health.note}</p>
      </section>
      {stats.length > 0 && <dl className={css.stats}>{stats.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>}
      {metrics && metrics.points.length > 0 && <MetricCharts metrics={metrics} />}
      {failed && <p className={css.bad} role="status">{words.charts.failed}</p>}
      <section className={css.section}>
        <h3>{words.details}</h3>
        <Facts rows={[
          [facts.data, run.dataset_repo, true], [facts.revision, run.revision.slice(0, 7), true], [facts.origin, originOf(run)], [facts.steps, run.steps], [facts.batch, run.batch_size],
          [facts.gpu, run.flavor, true], [facts.minutes, run.minutes], [facts.output, run.output, true], [facts.account, run.account], [facts.started, recentTime(run.created_at)],
        ]} />
        <p className={css.line}>
          {run.url && <a href={run.url} target="_blank" rel="noopener noreferrer">{words.jobPage}</a>}
          {run.output_state === "verified" && <a href={run.output_url} target="_blank" rel="noopener noreferrer">{words.onHub}</a>}
        </p>
        <Log id={run.id} />
      </section>
      {asking && canStop && (
        <Dialog title={words.stopAsk} onClose={() => setAsking(false)} actions={<>
          <Button onClick={() => setAsking(false)}>{words.keep}</Button>
          <Button variant="danger" why={operator ? undefined : words.viewOnly} onClick={() => { setAsking(false); void stopTraining(run.id); }}>{words.stop}</Button></>}>
          <p>{words.stopNote}</p>
        </Dialog>
      )}
    </article>
  );
}
function Log({ id }: { id: string }) {
  const [log, setLog] = useState<{ open: boolean; busy: boolean; text: string; why: string }>({ open: false, busy: false, text: "", why: "" });
  async function show() {
    if (log.open) { setLog({ ...log, open: false }); return; }
    setLog({ open: true, busy: true, text: "", why: "" });
    try {
      const read = await readLog(id);
      setLog((now) => ({ ...now, busy: false, text: read || words.noOutput }));
    } catch (error) { setLog((now) => ({ ...now, busy: false, why: words.logFailed((error as Error).message) })); }
  }
  return (
    <>
      <div><Button size="s" aria-expanded={log.open} busy={log.busy} onClick={() => void show()}>{log.open ? words.hideLog : words.showLog}</Button></div>
      {log.open && log.why && <p className={css.bad} role="alert">{log.why}</p>}
      {log.open && log.text && <pre className={css.log} tabIndex={0} aria-label={words.log}>{log.text}</pre>}
    </>
  );
}
