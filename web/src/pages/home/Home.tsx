import { ArrowRight } from "lucide-react";
import { useEffect, useRef, type ReactNode } from "react";
import { connected } from "../../state/arm";
import { useConfig } from "../../state/config";
import { datasetNeedsAttention, formatDay } from "../../state/datasetRules";
import { loadModels, useModels, useReadModels } from "../../state/models";
import { usePanel } from "../../state/panel";
import { loadDatasets, useForm, useRecording, type Dataset } from "../../state/recording";
import { useRobot } from "../../state/robot";
import { running, suggest } from "../../state/suggest";
import { isActive, loadTraining, useTraining, useWatchTraining, type Run } from "../../state/training";
import { isModel, progressOf } from "../../state/trainingRules";
import { text } from "../../text/en";
import { Button, CheckList, Panel, Progress, StatusDot } from "../../ui";
import { readiness, withReopen } from "../operate/ReadyPanel";
import css from "./Home.module.css";

const words = text.home;
const RECENT = 3;

/** A panel that is opened while the arm does something shows that. Home that was chosen stays. */
function useOpenOnWork() {
  const status = usePanel((panel) => panel.status);
  const looked = useRef(false);
  useEffect(() => {
    if (!status || looked.current) return;
    looked.current = true;
    const work = status.mode === "run" && !location.hash ? running(status) : null;
    if (!work) return;
    history.replaceState(null, "", work.href);
    window.dispatchEvent(new HashChangeEvent("hashchange"));
  }, [status]);
}

/** The lists; null: could not be read. `ready`: each one was read, or could not be. */
function useLists() {
  const link = usePanel((panel) => panel.link);
  const sets = useRecording(), models = useModels(), training = useTraining();
  useEffect(() => { if (link === "open") void loadDatasets(); }, [link]);
  useReadModels();
  useWatchTraining(false);
  return {
    datasets: sets.datasetsError ? null : sets.datasets, models: models.failed ? null : models.rows, runs: training.failed ? null : training.runs,
    ready: (sets.datasetsLoaded || sets.datasetsError) && (models.rows !== null || models.failed) && training.reads > 0,
  };
}

const Again = ({ load }: { load: () => unknown }) => <span className={css.again}>{words.unknown} <Button size="s" onClick={() => void load()}>{words.tryAgain}</Button></span>;

function Way({ datasets, models, runs }: Pick<ReturnType<typeof useLists>, "datasets" | "models" | "runs">) {
  const kept = datasets?.filter((row) => row.source !== "mock" && row.episodes) ?? [];
  const tries = models?.flatMap((model) => (model.dataset === null ? [] : model.tries)) ?? [];
  const arms = (["real", "sim"] as const).map((arm) => ({ arm, of: tries.filter((one) => one.target === arm) })).filter(({ of }) => of.length);
  const steps: { key: keyof typeof words.steps; href: string; load: () => unknown; body: ReactNode }[] = [
    { key: "record", href: "#/record", load: loadDatasets, body: datasets && words.recorded(kept.reduce((sum, row) => sum + row.episodes!, 0), kept.length) },
    { key: "train", href: "#/training", load: () => loadTraining(false), body: runs && words.trained(runs.filter(isModel).length, runs.filter(isActive).length) },
    { key: "run", href: "#/run", load: loadModels, body: models && (arms.length ? arms.map(({ arm, of }) => <span key={arm}>{`${words[arm]}: ${words.worked(of.filter(({ worked }) => worked).length, of.length)}`}</span>) : words.untried) },
  ];
  return (
    <Panel title={words.way}>
      <ol className={css.way}>{steps.map(({ key, href, load, body }) => <li key={key}><a href={href}>{words.steps[key]}</a>{body ? <span className={css.number}>{body}</span> : <Again load={load} />}</li>)}</ol>
    </Panel>
  );
}
function Recent<T>({ title, href, rows, none, load, children }: { title: string; href: string; rows: T[] | null; none: string; load: () => unknown; children: (row: T) => ReactNode }) {
  return (
    <Panel title={title} actions={<a href={href} aria-label={`${words.all}: ${title}`}>{words.all}</a>}>
      {!rows ? <Again load={load} /> : !rows.length ? <p className={css.hint}>{none}</p> : <ul className={css.rows}>{rows.slice(0, RECENT).map(children)}</ul>}
    </Panel>
  );
}
const datasetRow = (row: Dataset) => (
  <li key={row.dataset_id}><a href={`#/datasets/${encodeURIComponent(row.dataset_id)}`}>{row.name}</a>
    <span className={css.hint}>{[words.episodes(row.episodes ?? 0), row.created_at ? formatDay(row.created_at) : ""].filter(Boolean).join(" · ")}</span>
    {datasetNeedsAttention(row) && <StatusDot tone="warn" label={words.attention} />}</li>
);
function trainingRow(run: Run) {
  const how = progressOf(run);
  const label = ["failed", "cancelled"].includes(run.state) ? text.training.states[run.state]! : how.text; // the step alone looks like progress
  return <li key={run.id}><a href={`#/training/run/${encodeURIComponent(run.id)}`}>{run.dataset}</a>
    {how.bar ? <div className={css.bar}><Progress value={how.value} label={how.text} /></div> : <StatusDot tone={how.tone} label={label} />}</li>;
}

export function Home() {
  useOpenOnWork();
  const { link, status } = usePanel();
  const config = useConfig(), robot = useRobot();
  const form = useForm();
  const { ready, ...lists } = useLists();
  const there = link === "open" && status ? status : null;
  const items = there && there.mode === "run" ? withReopen(readiness(there, config, robot), there) : [];
  const wrong = items.filter(({ ok }) => !ok);
  const problem = wrong.find(({ key }) => key !== "rest") ?? null; // without a rest pose everything else still works
  const found = there && suggest({ status: there, problem, form, ...lists });
  // Only these rules look at the lists; the others are true at once.
  const shown = found && (ready || ["setup", "recording", "model", "replay", "teleop", "stopped", "fix"].includes(found.key)) ? found : null;
  const newest = lists.datasets && [...lists.datasets].sort((a, b) => (b.created_at ?? "").localeCompare(a.created_at ?? ""));
  return (
    <div className={css.page}>
      <section className={css.next} aria-label={words.next}>
        <p className={css.hint}>{words.next}</p>
        {shown ? <>
          <h2>{shown.title}</h2>
          <p>{shown.text}</p>
          <div className={css.actions}>
            <a className={css.go} href={shown.href}>{shown.go}<ArrowRight size={18} strokeWidth={1.8} aria-hidden /></a>
            {shown.also && <a href={shown.also.href}>{shown.also.label}</a>}
          </div></> : <p role="status">{there ? words.looking : words.waiting}</p>}
      </section>
      <div className={css.cards}>
        {there && there.mode === "run" && (
          <Panel title={words.now}>
            <StatusDot tone={there.state === "ESTOP" || there.state === "ERROR" ? "stop" : connected(there.state) ? "ok" : "off"}
              label={`${there.sim ? words.sim : there.mock ? words.mock : words.real}: ${text.states[there.state] ?? there.state}`} />
            {wrong.length > 0 && <CheckList items={wrong} />}
            {!connected(there.state) ? <p className={css.hint}>{words.notConnected}</p> : !wrong.length && items.length > 0 && <CheckList items={[{ key: "all", ok: true, label: words.good }]} />}
            {typeof there.host?.disk_free_gb === "number" && <p className={css.hint}>{words.disk(there.host.disk_free_gb)}</p>}
          </Panel>
        )}
        {ready && <Way {...lists} />}
        {ready && <Recent title={words.datasets} href="#/datasets" rows={newest} none={words.noDatasets} load={loadDatasets}>{datasetRow}</Recent>}
        {ready && <Recent title={words.trainings} href="#/training" rows={lists.runs} none={words.noTrainings} load={() => loadTraining(false)}>{trainingRow}</Recent>}
      </div>
    </div>
  );
}
