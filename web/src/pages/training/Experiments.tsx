import { Check, CircleHelp, CircleSlash, LoaderCircle, Pause, Play, TriangleAlert } from "lucide-react";
import { useEffect, useId, useState, type ReactNode } from "react";
import { AskAbout } from "../../chat/AskAbout";
import { trainingLink } from "../../chat/Card";
import { EndExperiment } from "../../chat/Experiment";
import { cardName, changeExperiment, declineStep, lastTest, loadExperiments, putAside, telling, useExperiments, useWatchExperiment, type Experiment, type ExperimentRow, type ExperimentStep } from "../../state/experiments";
import { usePanel, useSession } from "../../state/panel";
import { useTraining, type Run } from "../../state/training";
import { progressOf, recentTime, roughTime } from "../../state/trainingRules";
import { text } from "../../text/en";
import { Button, EmptyState, StatusDot, type Tone } from "../../ui";
import css from "./Experiments.module.css";

const words = text.experiments;
const at = (seconds: number) => recentTime(new Date(seconds * 1000).toISOString());
const capital = (name: string) => name.charAt(0).toUpperCase() + name.slice(1);
const Section = ({ title, children }: { title: string; children: ReactNode }) => <section aria-label={title} className={css.panel}><h3>{title}</h3>{children}</section>;
const Facts = ({ rows }: { rows: [string, string][] }) => <dl className={css.facts}>{rows.map(([name, value]) => <div key={name}><dt>{name}</dt><dd>{value}</dd></div>)}</dl>;

export function stateOf({ state, end }: Pick<ExperimentRow, "state" | "end">): { tone: Tone; label: string } {
  if (state === "ended") return { tone: end === "reached" ? "ok" : "off", label: words.ends[end ?? "stopped"] };
  return { tone: state === "planned" ? "off" : state === "working" || state === "waiting_job" ? "ok" : "warn", label: words.states[state] };
}
/** A person knows a model by the step that made it, or by its training. */
function nameOf({ steps, names }: Experiment, model: string): string {
  const made = steps.find(({ training }) => training === model);
  return made ? words.modelOf(made.n) : capital(names[model] ?? words.aModel);
}
type Tested = ExperimentStep & { result: { scores: Record<string, [number, number]> } };
const testsOf = ({ steps }: Experiment) => steps.filter((step): step is Tested => step.state === "done" && Boolean(step.result?.scores));
const placesOf = ({ result: { scores } }: Tested) => Math.max(...Object.values(scores).map(([, total]) => total));
/** In how many of these places it has to work. */
const wantedOf = ({ measure }: Experiment, places: number) => Math.ceil((measure.wanted * places) / measure.places);
const runOf = (runs: Run[], { training }: ExperimentStep) => runs.find(({ id }) => id === training);

/** What the trainings cost as far as it is known; null: nothing is. */
function useCost({ steps }: Experiment) {
  const runs = useTraining((training) => training.runs);
  const began = steps.filter(({ kind, state }) => kind === "training" && state !== "asked" && state !== "declined");
  const known = began.map((step) => runOf(runs, step)?.cost ?? null).filter((cost) => cost !== null);
  return { began: began.length, all: known.length === began.length, cost: known.length ? known.reduce((sum, cost) => sum + Number(cost), 0) : null };
}

/** What came of a step, by the code and never by the assistant. */
function resultOf(one: Experiment, step: ExperimentStep, run: Run | undefined): string {
  const { kind, state, made, result, dataset } = step, say = words.step;
  if (state === "declined") return say.declined;
  if (state === "failed") return say.failed;
  if (state === "running") return kind !== "training" ? say.running : run ? progressOf(run).text : step.training ? say.running : say.unsure;
  if (kind === "episodes") return say.kept(made ?? 0, result?.tries ?? null);
  if (kind === "merge") return dataset ? say.joined(dataset) : "";
  if (kind === "training") return run ? say.trained(run.steps, run.cost) : "";
  const scores = Object.entries(result?.scores ?? {}), last = kind === "final_exam";
  if (scores.length !== 1) return scores.map(([model, [worked, total]]) => say.score(nameOf(one, model), worked, total)).join(" ");
  const [worked, total] = scores[0]![1];
  return `${say.worked(worked)} ${say.wanted(wantedOf(one, total), last ? total : null)}`;
}
function linkOf({ kind, training, job, dataset, state, result }: ExperimentStep): string {
  if (kind === "training") return training ? `#/training/run/${encodeURIComponent(training)}` : state === "running" ? "#/training" : "";
  if (result?.round) return `#/run/round/${encodeURIComponent(result.round)}`;
  if (state === "done" && dataset) return `#/datasets/${encodeURIComponent(dataset)}`;
  return job ? `#/activity/${encodeURIComponent(job)}` : "";
}
/** A training begins only in its form, where its price is approved. */
function Waiting({ one, step }: { one: Experiment; step: ExperimentStep }) {
  const { operator } = useSession();
  const card = useExperiments(({ cards }) => cards[cardName(step)]), doing = useExperiments((all) => all.doing);
  if (one.state === "paused" || one.state === "ended") return <p>{words.step.asked}</p>;
  const steps = card?.body.steps;
  return <>
    <p>{card === null ? words.step.cardGone : card?.changed ? text.chat.card.changedNow : `${typeof steps === "number" ? `${words.step.size(steps)} ` : ""}${words.step.asked}`}</p>
    <div className={css.actions}>
      {card && !card.changed && operator && <a className={css.go} href={trainingLink(card, step.chat!)}>{text.chat.card.start.training}</a>}
      <Button size="s" busy={doing === "decline"} disabled={!card || Boolean(doing)} why={operator ? undefined : text.why.control} tucked onClick={() => void declineStep(one.id, step)}>{text.chat.card.notNow}</Button>
    </div>
  </>;
}
const ICONS = { asked: CircleHelp, running: LoaderCircle, done: Check, failed: TriangleAlert, declined: CircleSlash };
function StepRow({ one, step }: { one: Experiment; step: ExperimentStep }) {
  const run = useTraining(({ runs }) => runOf(runs, step));
  const { n, kind, state, began_at, ended_at, why } = step, Icon = ICONS[state], link = linkOf(step), { title, since } = words.step;
  return (
    <li data-state={state}>
      <Icon size={18} strokeWidth={2} role="img" aria-label={words.step.states[state]} />
      <div className={css.step}>
        <div className={css.line}><h4>{n}. {kind === "episodes" ? title.episodes(step.episodes) : kind === "exam" ? title.exam(one.measure.places) : title[kind]()}</h4>
          <span className={css.quiet}>{ended_at === null ? since(at(began_at)) : `${at(began_at)}, ${roughTime(ended_at - began_at)}`}</span></div>
        {state === "asked" ? <Waiting one={one} step={step} /> : <p>{resultOf(one, step, run)}</p>}
        {why && <p className={css.quiet}>{words.step.why(why)}</p>}
        {link && <a href={link}>{words.open}</a>}
      </div>
    </li>
  );
}

function Tests({ one }: { one: Experiment }) {
  const newest = new Map<string, [number, number]>();
  for (const { result } of testsOf(one)) for (const [model, score] of Object.entries(result.scores)) newest.set(model, score);
  if (!newest.size) return null;
  const { wanted, places } = one.measure;
  return (
    <Section title={words.tests}>
      <div className={css.tests}>{[...newest].map(([model, [worked, total]]) => (
        <div key={model}>
          <div className={css.line}><span>{nameOf(one, model)}</span><strong>{words.of(worked, total)}</strong></div>
          <div role="meter" className={css.bar} aria-label={nameOf(one, model)} aria-valuemin={0} aria-valuemax={total} aria-valuenow={worked} aria-valuetext={words.of(worked, total)}>
            <span style={{ width: `${(100 * worked) / Math.max(total, 1)}%` }} /><i style={{ left: `${(100 * wanted) / places}%` }} />
          </div>
        </div>))}</div>
      <p className={css.quiet}>{words.line(wanted, places)}</p>
    </Section>
  );
}
const ORDER = ["back left", "back right", "left", "right", "back", "front left", "front right", "front"]; // as seen from behind the arm
function Areas({ one, title }: { one: Experiment; title: string }) {
  const model = one.best?.model ?? "", counts = useExperiments(({ reports }) => reports[telling(one) ?? ""]?.areas?.[model]);
  const cells = Object.entries(counts ?? {}).filter(([, { total }]) => total > 0).sort(([a], [b]) => ORDER.indexOf(a) - ORDER.indexOf(b));
  if (!cells.length) return null;
  const rates = cells.map(([, { worked, total }]) => worked / total), least = Math.min(...rates);
  const weak = rates.filter((rate) => rate === least).length === 1 && cells.length > 1;
  return (
    <Section title={title}>
      <ul className={css.areas} data-wide={cells.some(([name]) => /left|right/.test(name)) || undefined}>{cells.map(([name, { worked, total }], i) => (
        <li key={name} data-weak={(weak && rates[i] === least) || undefined}><strong>{words.of(worked, total)}</strong><span>{text.exam.areaNames[name] ?? name}</span></li>))}</ul>
      <p className={css.arm}>{words.arm}</p>
    </Section>
  );
}
function Limits({ one }: { one: Experiment }) {
  const { cost, all } = useCost(one), { limits, left, started_at, paid } = one;
  const [now, setNow] = useState(() => Date.now() / 1000);
  useEffect(() => { const timer = setInterval(() => setNow(Date.now() / 1000), 60_000); return () => clearInterval(timer); }, []);
  const rest = started_at === null ? null : started_at + limits.days * 86400 - now;
  const ends = rest === null ? words.afterDays(limits.days) : rest <= 0 ? words.soon : rest >= 129_600 ? words.inDays(Math.round(rest / 86400)) : words.inTime(roughTime(rest));
  return (
    <Section title={words.limits}>
      <Facts rows={[
        [words.episodes, words.of(limits.episodes - left.episodes, limits.episodes)], [words.trainings, words.of(limits.trainings - left.trainings, limits.trainings)],
        [words.answers, words.answersOf(paid, limits.usd)], [words.endsBy, ends],
      ]} />
      <p className={css.quiet}>{words.price}{cost === null ? "" : words.soFar(cost, all)}.</p>
    </Section>
  );
}
function Notes({ notes }: Experiment) {
  if (!notes.length) return null;
  return (
    <Section title={words.notes}>
      <ul className={css.plain}>{notes.toReversed().map((note, i) => <li key={i}><p>{note.text}</p><span className={css.quiet}>{words.opinion(at(note.at))}</span></li>)}</ul>
      <p className={css.quiet}>{words.inSteps}</p>
    </Section>
  );
}
function Result({ one }: { one: Experiment }) {
  const tests = testsOf(one), last = lastTest(one), score = last?.result?.scores && Object.values(last.result.scores)[0];
  const models = [...new Set(tests.flatMap(({ result }) => Object.keys(result.scores)))];
  return (
    <Section title={words.result}>
      {score ? <><p className={css.big}>{words.of(...score)}</p><p>{words.newPlaces(wantedOf(one, score[1]))}</p></> : <p>{words.noLast}</p>}
      {tests.length > 0 && <div className={css.scroll}><table className={css.table}>
        <thead><tr><th scope="col">{words.test}</th>{models.map((model) => <th key={model} scope="col">{nameOf(one, model)}</th>)}</tr></thead>
        <tbody>{tests.map((step) => <tr key={step.n}><th scope="row">{words.testAt(step.n, placesOf(step))}</th>{models.map((model) => <td key={model}>{step.result.scores[model]?.[0] ?? words.untested}</td>)}</tr>)}</tbody>
      </table></div>}
    </Section>
  );
}
function Unknown({ one }: { one: Experiment }) {
  const row = useExperiments(({ reports }) => reports[telling(one) ?? ""]?.models.find(({ model }) => model === one.best?.model));
  const score = one.best && lastTest(one)?.result?.scores?.[one.best.model];
  return <Section title={words.unknown}><ul className={css.plain}><li>{words.realArm}</li>{row && score && <li>{words.rate(score[1], row.low, row.high)}</li>}</ul></Section>;
}
function Took({ one }: { one: Experiment }) {
  const { began, cost, all } = useCost(one), { limits, left, started_at, paid, steps } = one;
  const decided = Number(started_at !== null) + steps.filter(({ kind, state }) => kind === "training" && state !== "asked").length;
  return <Section title={words.took}><Facts rows={[
    [words.episodes, `${limits.episodes - left.episodes}`], [words.trainings, words.tookTrainings(began, cost, all)], [words.answers, words.usd(paid)], [words.decisions, `${decided}`],
  ]} /></Section>;
}

function Head({ one }: { one: Experiment }) {
  const { operator } = useSession();
  const doing = useExperiments((all) => all.doing), why = useExperiments((all) => all.why[one.id]);
  const { id, state, goal, scene, measure, started_at, ended_at, best, paused, by } = one, locked = operator ? undefined : text.why.control;
  const press = (what: Parameters<typeof changeExperiment>[1]) => ({ busy: doing === what, disabled: Boolean(doing), why: locked, tucked: true, onClick: () => void changeExperiment(id, what) });
  const over = state === "ended", reason = state === "paused" && words.paused[paused ?? ""];
  return (
    <section className={`${css.panel} ${css.head}`}>
      <div className={css.top}>
        <StatusDot {...stateOf(one)} />
        <div className={css.actions}>
          {state === "planned" && <Button size="s" variant="primary" icon={Play} {...press("start")}>{words.start}</Button>}
          {state === "paused" && <Button size="s" variant="primary" icon={Play} {...press("go_on")}>{words.goOn}</Button>}
          {!over && state !== "planned" && state !== "paused" && <Button size="s" icon={Pause} {...press("pause")}>{words.pause}</Button>}
          {!over && <EndExperiment id={id} />}
          {over && best && <a className={css.go} href={`#/run/${encodeURIComponent(best.model)}`}>{words.run}</a>}
          {over && <AskAbout message={words.ask(goal)} />}
        </div>
      </div>
      <h2>{goal}</h2>
      <p>{words.goal(measure.wanted, measure.places)}</p>
      <p className={css.quiet}>{words.where(scene.name, scene.gripper_turn)} {started_at === null ? words.suggested(by) : ended_at === null ? words.started(at(started_at)) : words.until(at(started_at), at(ended_at))}</p>
      {reason && <div className={css.paused}><p>{reason[0]}. {reason[1]}</p></div>}
      {why && <p role="alert" className={css.bad}>{why}</p>}
    </section>
  );
}
function Page({ one }: { one: Experiment }) {
  const title = useId(), over = one.state === "ended";
  return (
    <article className={css.column} aria-label={one.goal}>
      <Head one={one} />
      <div className={css.grid}>
        <div className={css.column}>
          {over && <Result one={one} />}
          <section className={css.panel}><h3 id={title}>{words.steps}</h3>
            {one.steps.length ? <ol aria-labelledby={title} className={css.steps} reversed>{one.steps.toReversed().map((step) => <StepRow key={step.n} one={one} step={step} />)}</ol> : <p className={css.quiet}>{words.noSteps}</p>}
          </section>
        </div>
        <div className={css.column}>
          {over ? <><Unknown one={one} /><Areas one={one} title={words.areasEnd} /><Took one={one} /></> : <><Tests one={one} /><Areas one={one} title={words.areas} /><Limits one={one} /></>}
          <Notes {...one} />
        </div>
      </div>
    </article>
  );
}

function Damaged({ id }: { id: string }) {
  const { operator } = useSession(), { doing, why } = useExperiments();
  return (
    <section className={css.panel}>
      <p>{words.unreadable}</p>
      <div className={css.actions}><Button size="s" busy={doing === "put_aside"} disabled={Boolean(doing)} why={operator ? undefined : text.why.control} tucked onClick={() => void putAside(id)}>{words.putAside}</Button></div>
      {why[id] && <p role="alert" className={css.bad}>{why[id]}</p>}
    </section>
  );
}

/** `#/training/experiments`: the one that goes on, else the newest. `…/<id>`: this one. */
export function Experiments({ id }: { id?: string }) {
  const { rows, unreadable, failed, known, problem } = useExperiments();
  const link = usePanel((panel) => panel.link);
  useEffect(() => { if (link === "open") void loadExperiments(); }, [link, id]);
  const shown = id ?? rows?.find(({ state }) => state !== "ended")?.id ?? rows?.[0]?.id ?? null;
  useWatchExperiment(shown);
  const one = shown ? known[shown] : undefined, wrong = shown ? problem[shown] : failed;
  const others = rows?.filter((row) => row.id !== shown) ?? [];
  return <>
    {!shown && rows && <EmptyState title={words.empty} text={words.emptyText} action={<AskAbout message={words.askFor} />} />}
    {wrong && <p className={css.bad} role="status">{wrong === "gone" ? words.gone : words.failed(wrong)}</p>}
    {one && wrong !== "gone" ? <Page key={one.id} one={one} /> : !wrong && (shown || !rows) && <p className={css.quiet} role="status">{words.loading}</p>}
    {others.length > 0 && <Section title={words.others}><ul className={css.plain}>{others.map((row) => (
      <li key={row.id} className={css.row}><a href={`#/training/experiments/${encodeURIComponent(row.id)}`}>{row.goal}</a><span className={css.actions}><StatusDot {...stateOf(row)} /><span className={css.quiet}>{at(row.created_at)}</span></span></li>))}</ul></Section>}
    {unreadable.map((name) => <Damaged key={name} id={name} />)}
  </>;
}
