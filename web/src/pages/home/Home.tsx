import { ArrowRight } from "lucide-react";
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode, type RefObject } from "react";
import { NOTHING_COVERED, safeArea } from "../../shell/safeArea";
import { useWidth } from "../../shell/useWidth";
import { WelcomeArm } from "../../stage/WelcomeArm";
import { connected } from "../../state/arm";
import { useConfig } from "../../state/config";
import { datasetNeedsAttention, formatDay } from "../../state/datasetRules";
import { loadModels, useModels, useReadModels } from "../../state/models";
import { usePanel, useStatus } from "../../state/panel";
import { every } from "../../state/every";
import { addTo, loadDatasets, setForm, useRecording, type Dataset } from "../../state/recording";
import { usePrefs } from "../../state/prefs";
import { useRobot } from "../../state/robot";
import { running, suggest, type Suggestion } from "../../state/suggest";
import { stateName } from "../../state/stateName";
import { isActive, loadTraining, useTraining, useWatchTraining, type Run } from "../../state/training";
import { isModel, progressOf } from "../../state/trainingRules";
import { text } from "../../text/en";
import { Button, CheckList, Panel, Progress, StatusDot } from "../../ui";
import { readiness, withReopen } from "../operate/ReadyPanel";
import { Suggestions } from "../training/Suggestions";
import css from "./Home.module.css";

const words = text.home;
const RECENT = 3;
const TOP_BAR_PX = 64;
const PAGE_TOP_PX = 80; // where the page begins without warnings

/** A panel that is opened while the arm does something shows that. Home that was chosen stays, and
 *  so does the one that Back leads to: the address without a page is given one here. */
function useOpenOnWork() {
  const status = usePanel((panel) => (panel.link === "open" ? panel.status : null));
  const looked = useRef(false);
  useEffect(() => {
    if (!status || looked.current) return;
    looked.current = true;
    if (location.hash) return;
    const work = status.mode === "run" && !status.worker_stale ? running(status) : null;
    history.replaceState(null, "", work?.href ?? `#/${usePrefs.getState().start}`);
    window.dispatchEvent(new HashChangeEvent("hashchange"));
  }, [status]);
}

const AGAIN_MS = 30_000;
const again = () => Promise.all([loadDatasets(), loadModels()]);
/** The lists; null: could not be read. `ready`: each one was read, or could not be. `fresh`: since
 *  this page was opened, and for the arm and the folder in use; older ones suggest nothing. */
function useLists() {
  const link = usePanel((panel) => panel.link);
  const generation = useStatus((status) => status.generation, null);
  const sets = useRecording(), models = useModels(), training = useTraining();
  const now = `${link} ${generation}`;
  const [first] = useState({ models: models.reads, training: training.reads });
  const [readFor, setReadFor] = useState("");
  useEffect(() => {
    if (link !== "open") return;
    let here = true;
    void loadDatasets().then(() => { if (here) setReadFor(now); });
    const stop = every(AGAIN_MS, again);
    return () => { here = false; stop(); };
  }, [link, now]);
  useReadModels();
  useWatchTraining(false);
  return {
    datasets: sets.datasetsError ? null : sets.datasets, models: models.failed ? null : models.rows, runs: training.failed ? null : training.runs,
    ready: (sets.datasetsLoaded || sets.datasetsError) && (models.rows !== null || models.failed) && training.reads > 0,
    fresh: readFor === now && models.reads > first.models && training.reads > first.training,
  };
}

const Again = ({ load }: { load: () => unknown }) => <span className={css.again}>{words.unknown} <Button size="s" onClick={() => void load()}>{words.tryAgain}</Button></span>;

function Way({ datasets, models, runs }: Pick<ReturnType<typeof useLists>, "datasets" | "models" | "runs">) {
  const kept = datasets?.filter((row) => row.source !== "mock" && !row.linked && row.episodes) ?? [];
  const tries = models?.flatMap((model) => (model.dataset === null ? [] : model.tries)) ?? [];
  const arms = (["real", "sim"] as const).map((arm) => ({ arm, of: tries.filter((one) => one.target === arm) })).filter(({ of }) => of.length);
  const steps: { key: keyof typeof words.steps; href: string; load: () => unknown; body: ReactNode }[] = [
    { key: "record", href: "#/record", load: loadDatasets, body: datasets && words.recorded(kept.reduce((sum, row) => sum + row.episodes!, 0), kept.length, datasets.filter((row) => row.source === "mock").length) },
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

/** Record opens with the dataset chosen: the person still starts it there. */
function prepare({ prepare: form }: Suggestion, href: string) {
  if (!form || href !== "#/record") return;
  addTo(form.row);
  if (form.episodes) setForm({ episodes: form.episodes });
}

type Box = RefObject<HTMLElement | null>;
/** What the text, the suggestions and the cards leave free of the stage behind them: the arm stands there. */
function useFree(wide: boolean, stage: Box, next: Box, foot: Box) {
  const [area, setArea] = useState(NOTHING_COVERED);
  useLayoutEffect(() => {
    const [behind, left, below] = [stage.current!, next.current!, foot.current!];
    const measure = () => setArea((before) => {
      const room = behind.getBoundingClientRect();
      const warnings = left.parentElement!.getBoundingClientRect().top - room.top - PAGE_TOP_PX; // they push the page down
      const covered = wide ? safeArea(room, { top: TOP_BAR_PX + Math.max(0, warnings), aside: left.getBoundingClientRect(), panel: null, bottom: [below.getBoundingClientRect()] }) : NOTHING_COVERED;
      return JSON.stringify(covered) === JSON.stringify(before) ? before : covered;
    });
    measure();
    const observer = new ResizeObserver(measure);
    for (const box of [behind, left, below]) observer.observe(box);
    return () => observer.disconnect();
  }, [wide, stage, next, foot]);
  return area;
}

export function Home() {
  useOpenOnWork();
  const stage = useRef<HTMLDivElement>(null), next = useRef<HTMLElement>(null), foot = useRef<HTMLDivElement>(null);
  const wide = useWidth(900);
  const area = useFree(wide, stage, next, foot);
  const { link, status } = usePanel();
  const config = useConfig(), robot = useRobot();
  const goal = useRecording((recording) => recording.goal);
  const { ready, fresh, ...lists } = useLists();
  const there = link === "open" && status ? status : null;
  const items = there && there.mode === "run" && !there.worker_stale ? withReopen(readiness(there, config, robot), there) : [];
  const wrong = items.filter(({ ok }) => !ok);
  const problem = wrong.find(({ key }) => key !== "rest" && key !== "uncalibrated") ?? null; // the first hinders nothing, the other has a step of its own
  const found = there && suggest({ status: there, problem, goal, ...lists, needsSetup: config?.needs_setup === true, uncalibrated: config?.uncalibrated ?? [] });
  // Only these rules look at the lists; the others are true at once.
  const shown = found && ((ready && fresh) || ["setup", "stale", "recording", "model", "replay", "teleop", "stopped", "fix", "calibrate", "connect"].includes(found.key)) ? found : null;
  const newest = lists.datasets && [...lists.datasets].sort((a, b) => (b.created_at ?? "").localeCompare(a.created_at ?? ""));
  return (
    <div className={css.page}>
      <section ref={next} className={css.next} aria-label={words.next}>
        <p className={css.hint}>{words.next}</p>
        {shown ? <>
          <h2>{shown.title}</h2>
          <p>{shown.text}</p>
          <div className={css.actions}>
            <a className={css.go} href={shown.href} onClick={() => prepare(shown, shown.href)}>{shown.go}<ArrowRight size={18} strokeWidth={1.8} aria-hidden /></a>
            {shown.also && <a href={shown.also.href} onClick={() => prepare(shown, shown.also!.href)}>{shown.also.label}</a>}
          </div></> : <p role="status">{there ? words.looking : words.waiting}</p>}
      </section>
      <div ref={stage} className={css.stage}><WelcomeArm covered={area} beside={wide} /></div>
      <div ref={foot} className={css.foot}>
        <Suggestions />
        <div className={css.cards}>
          {there && there.mode === "run" && !there.worker_stale && (
            <Panel title={words.now}>
              <StatusDot tone={there.state === "ESTOP" || there.state === "ERROR" ? "stop" : connected(there.state) ? "ok" : "off"}
                label={`${there.sim ? words.sim : there.mock ? words.mock : words.real}: ${stateName(there)}`} />
              {config?.needs_setup && <p>{words.noArms} <a href="#/setup">{words.setUp}</a></p>}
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
    </div>
  );
}
