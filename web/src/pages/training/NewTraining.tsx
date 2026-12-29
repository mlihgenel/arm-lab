import { useEffect, useRef, useState } from "react";
import { Warnings } from "../../chat/Card";
import { go } from "../../routes";
import { dismissProposal, useAssistantList, type Proposal } from "../../state/assistant";
import { readCard, trainingSource } from "../../state/chat";
import { notify, usePanel, useSession } from "../../state/panel";
import { loadDatasets, useRecording } from "../../state/recording";
import { previewTraining, readPrices, startTraining, useModelNow, useTraining, type Plan, type Prices, type Request } from "../../state/training";
import { finished, isModel, lacks } from "../../state/trainingRules";
import { text } from "../../text/en";
import { Button, Field, NumberField, Segmented } from "../../ui";
import { CostDialog } from "./CostDialog";
import css from "./Training.module.css";

const words = text.training.start;
const KINDS = ["dataset", "resume", "finetune"] as const;
type Kind = (typeof KINDS)[number];
const MOST_STEPS = 500_000, PILOT_STEPS = 20_000; // 20 000 steps were enough for a first model of one simple task
const LENGTHS = ["quick", "normal", "long", "custom"] as const;
type Length = (typeof LENGTHS)[number];

export function NewTraining({ kind, id, suggestion }: { kind?: string; id?: string; suggestion?: string }) {
  const link = usePanel((panel) => panel.link);
  useEffect(() => { if (link === "open") void loadDatasets(); }, [link]);
  const known = KINDS.find((one) => one === kind);
  if (!known || !id) return <Choose />;
  const [, chat, card] = /^chat-(\w+)-(\w+)$/.exec(suggestion ?? "") ?? [];
  if (chat && card) return <FromCard key={`${known}:${id}:${suggestion}`} kind={known} id={id} chat={chat} card={card} />;
  return suggestion ? <Suggested key={`${known}:${id}:${suggestion}`} kind={known} id={id} suggestion={suggestion} /> : <From key={`${known}:${id}`} kind={known} id={id} />;
}
function Choose() {
  const datasets = useRecording((state) => state.datasets), loaded = useRecording((state) => state.datasetsLoaded);
  const models = useTraining((training) => training.runs).filter(isModel), listed = useTraining((training) => training.loaded);
  const uploaded = datasets.filter((row) => row.hub_revision);
  return (
    <div className={css.halves}>
      <section className={css.panel}>
        <h2>{words.data}</h2><p className={css.hint}>{words.dataNote}</p>
        {loaded && !uploaded.length && <p>{words.noData} <a href="#/datasets">{words.datasets}</a></p>}
        <ul className={css.choices}>{uploaded.map((row) => <li key={row.dataset_id}><a href={`#/training/new/dataset/${encodeURIComponent(row.dataset_id)}`}>{row.name}</a></li>)}</ul>
      </section>
      <section className={css.panel}>
        <h2>{words.model}</h2><p className={css.hint}>{words.modelNote}</p>
        {listed && !models.length && <p className={css.hint}>{text.training.noModels}</p>}
        <ul className={css.choices}>{models.map((run) => <li key={run.id}><a href={`#/training/model/${encodeURIComponent(run.id)}`}>{run.output}</a>
          <span className={css.hint}>{finished(run) ? text.training.model.finished : text.training.model.cut(run.checkpoint_step!)}</span></li>)}</ul>
      </section>
    </div>
  );
}

/** What fills in the form. `card`: of the chat, that this pays for. `began`: what to do when it was paid for. */
interface Suggestion extends Pick<Proposal, "steps" | "batch_size" | "dataset_id"> { card?: { chat: string; id: string }; began?: () => void }
const isFrom = (kind: Kind, id: string, body: Proposal) => { const [one, from] = trainingSource(body); return one === kind && from === id; };

/** The usual form with what stands on a card of the chat. */
function FromCard({ kind, id, chat, card }: { kind: Kind; id: string; chat: string; card: string }) {
  const [first, setFirst] = useState<{ suggested: Suggestion | null; reason: string; warnings?: string[] } | null>(null);
  useEffect(() => {
    let on = true;
    const none = () => { if (on) setFirst({ suggested: null, reason: "" }); };
    readCard(chat, card).then((found) => {
      if (!on) return;
      if (!found || found.kind !== "training" || found.outcome !== null || found.changed) { none(); return; }
      const body = found.body as unknown as Proposal, { steps, batch_size, dataset_id, reason } = body;
      if (!isFrom(kind, id, body)) { none(); return; }
      setFirst({ suggested: { steps, batch_size, dataset_id, card: { chat, id: card } }, reason, warnings: found.warnings });
    }, none);
    return () => { on = false; };
  }, [kind, id, chat, card]);
  if (!first) return <p className={css.hint} role="status">{text.training.loading}</p>;
  const { suggested, reason, warnings } = first;
  return <><p className={suggested ? css.hint : css.warn} role="status">{suggested ? text.chat.card.filled(reason) : text.chat.card.gone}</p>
    {suggested && <Warnings of={warnings} />}
    <From kind={kind} id={id} suggested={suggested ?? undefined} /></>;
}

/** The usual form with what an AI app suggested. As it was opened: a newer one does not change what is typed. */
function Suggested({ kind, id, suggestion }: { kind: Kind; id: string; suggestion: string }) {
  const { rows, failed } = useAssistantList("proposals");
  const [first, setFirst] = useState<{ found: Proposal | null } | null>(null);
  if (!first && (rows || failed)) setFirst({ found: rows?.find((row) => row.id === suggestion && !row.problem && row.kind === "training" && isFrom(kind, id, row)) ?? null });
  if (!first) return <p className={css.hint} role="status">{text.training.loading}</p>;
  const { found } = first;
  return <><p className={found ? css.hint : css.warn} role="status">{found ? text.assistant.suggestions.filled(found.by, found.reason) : text.assistant.suggestions.gone}</p>
    <From kind={kind} id={id} suggested={found ? { ...found, began: () => void dismissProposal(found.id).catch(() => { /* it is still there to dismiss */ }) } : undefined} /></>;
}
/** What the training starts from. `why`: it cannot start from it now. */
function useSource(kind: Kind, id: string) {
  const datasets = useRecording((state) => state.datasets), loaded = useRecording((state) => state.datasetsLoaded);
  const { runs, loaded: listed, now } = useTraining();
  useModelNow(kind === "dataset" ? null : id);
  if (kind === "dataset") {
    const row = datasets.find((one) => one.dataset_id === id);
    if (!row) return { name: "", href: "", done: 0, why: loaded ? words.noDataset : text.training.loading, waits: !loaded };
    return { name: row.name, href: `#/datasets/${encodeURIComponent(id)}`, done: 0, why: row.hub_revision ? "" : words.needsUpload, waits: false };
  }
  const run = runs.find((one) => one.id === id && isModel(one));
  if (!run) return { name: "", href: "", done: 0, why: listed ? text.training.gone : text.training.loading, waits: !listed };
  const why = lacks(run, now, kind);
  return { name: run.output, href: `#/training/model/${encodeURIComponent(id)}`, run, done: now?.checkpoint_step ?? 0, why, waits: now?.id !== id };
}
function From({ kind, id, suggested }: { kind: Kind; id: string; suggested?: Suggestion }) {
  const source = useSource(kind, id);
  const link = usePanel((panel) => panel.link);
  const [prices, setPrices] = useState<Prices | null>(null);
  const [failed, setFailed] = useState("");
  const [asked, setAsked] = useState(0);
  const ready = link === "open" && !source.why;
  useEffect(() => {
    if (!ready) return;
    let on = true;
    readPrices().then((read) => { if (on) { setPrices(read); setFailed(""); } }, (error: Error) => { if (on) setFailed(words.unavailable(error.message)); });
    return () => { on = false; };
  }, [ready, asked]);
  return (
    <section className={css.panel}>
      <h2>{words.from[kind]}</h2>
      {source.name && <p>{words.source} <a className={css.mono} href={source.href}>{source.name}</a></p>}
      {source.why && <p className={source.waits ? css.hint : css.bad} role="status">{source.why}</p>}
      {!source.why && !prices && !failed && <p className={css.hint} role="status">{text.training.loading}</p>}
      {failed && !prices && <p className={css.bad} role="alert">{failed} <Button size="s" onClick={() => { setFailed(""); setAsked(asked + 1); }}>{text.training.tryAgain}</Button></p>}
      {prices && !source.why && <Form kind={kind} id={id} name={source.name} done={source.done} batch={source.run?.batch_size ?? null} total={source.run?.steps ?? 0} prices={prices} suggested={suggested} />}
    </section>
  );
}

interface FormProps { kind: Kind; id: string; name: string; done: number; batch: number | null; total: number; prices: Prices; suggested?: Suggestion }
function Form({ kind, id, name, done: now, batch: had, total, prices, suggested }: FormProps) {
  const { defaults, hardware, max_job_usd } = prices;
  const { operator } = useSession();
  const uploaded = useRecording((state) => state.datasets).filter((row) => row.hub_revision);
  const [done] = useState(now); // as the form was opened: the agent looks again before it starts
  const inRatio = (wanted: number) => Math.min(1440, Math.max(10, Math.round((defaults.minutes * wanted) / defaults.steps)));
  const [length, setLength] = useState<Length>(suggested ? "custom" : "normal");
  const [steps, setSteps] = useState<number | null>(suggested ? suggested.steps : kind === "resume" ? Math.min(MOST_STEPS, total > done ? total : done + defaults.steps) : defaults.steps);
  const [minutes, setMinutes] = useState<number | null>(suggested?.steps ? inRatio(kind === "resume" ? Math.max(1, suggested.steps - done) : suggested.steps) : defaults.minutes);
  const [batch, setBatch] = useState<number | null>(suggested?.batch_size ?? defaults.batch_size);
  const [flavor, setFlavor] = useState(defaults.flavor);
  const [data, setData] = useState((kind === "finetune" && suggested?.dataset_id) || "");
  const [review, setReview] = useState<{ request: Request; plan: Plan; note: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [why, setWhy] = useState("");
  const sending = useRef(false); // money: a second press before the first render must not count
  const here = useRef(true);
  useEffect(() => { here.current = true; return () => { here.current = false; }; }, []);
  if (review && !operator) setReview(null); // it is asked again by who has control then

  function pick(next: Length) {
    setLength(next);
    setWhy("");
    const wanted = { quick: Math.min(PILOT_STEPS, defaults.steps), normal: defaults.steps, long: Math.min(MOST_STEPS, 2 * defaults.steps), custom: null }[next];
    if (wanted === null) return;
    setSteps(wanted); setMinutes(inRatio(wanted)); setBatch(defaults.batch_size);
  }
  const own = kind === "resume" || length === "custom";
  const row = uploaded.find((one) => one.dataset_id === data);
  const complete = steps !== null && minutes !== null && batch !== null && (kind !== "finetune" || row);

  function request(): Request {
    const options = { steps: steps!, flavor, minutes: minutes! };
    if (kind === "resume") return { parent: id, options }; // with the data and the batch size it had
    const full = { ...options, batch_size: batch! };
    return kind === "dataset" ? { dataset: name, dataset_id: id, options: full } : { parent: id, dataset: row!.name, dataset_id: row!.dataset_id, options: full };
  }
  async function look(wanted: Request, note = "") {
    setBusy(true); setWhy("");
    try {
      const plan = await previewTraining(wanted);
      if (usePanel.getState().status?.operator) setReview({ request: wanted, plan, note });
    } catch (error) { setWhy(words.refused((error as Error).message)); }
    setBusy(false);
  }
  async function start() {
    if (!review || sending.current) return;
    sending.current = true;
    const { request: wanted, plan } = review;
    setReview(null); setBusy(true); setWhy("");
    const answer = await startTraining(wanted, plan.approval, suggested?.card);
    sending.current = false;
    if ("run" in answer) suggested?.began?.();
    if (!here.current) { // paid: also told when the page was left meanwhile
      if ("why" in answer) notify({ text: answer.why, source: "training", sticky: true });
      return;
    }
    setBusy(false);
    if ("run" in answer) go(`training/run/${encodeURIComponent(answer.run.id)}`);
    else if (answer.again) await look(wanted, words.again);
    else setWhy(answer.why);
  }
  return (
    <form className={css.form} onSubmit={(event) => { event.preventDefault(); if (complete && operator && !busy) void look(request()); }}>
      {kind !== "dataset" && <p className={css.hint}>{kind === "resume" ? words.resumeNote(done, had) : words.finetuneNote}</p>}
      {kind === "finetune" && <Field label={words.choose}><select value={data} disabled={busy} onChange={({ target }) => { setData(target.value); setWhy(""); }}>
        <option value="">{words.chooseNone}</option>{uploaded.map((one) => <option key={one.dataset_id} value={one.dataset_id}>{one.name}</option>)}</select></Field>}
      {kind === "finetune" && !uploaded.length && <p className={css.warn}>{words.noData}</p>}
      {kind !== "resume" && <Segmented<Length> label={words.length} value={length} disabled={busy} onChange={pick} options={LENGTHS.map((value) => ({ value, label: words.lengths[value] }))} />}
      {own ? <div className={css.fields}>
        <NumberField label={kind === "resume" ? words.total : words.steps} value={steps} min={kind === "resume" ? done + 1 : 1} max={MOST_STEPS} whole disabled={busy} onChange={(value) => { setSteps(value); setWhy(""); }} />
        {kind !== "resume" && <NumberField label={words.batch} value={batch} min={1} max={256} whole disabled={busy} onChange={(value) => { setBatch(value); setWhy(""); }} />}
        <NumberField label={words.minutes} value={minutes} min={10} max={1440} whole disabled={busy} onChange={(value) => { setMinutes(value); setWhy(""); }} />
      </div> : <p className={css.hint}>{words.lengthNote(steps!, minutes!)}</p>}
      <Field label={words.gpu}><select value={flavor} disabled={busy} onChange={({ target }) => { setFlavor(target.value); setWhy(""); }}>
        {hardware.map((one) => <option key={one.name} value={one.name}>{words.gpuOption(one.title, one.usd_per_hour, one.available)}</option>)}</select></Field>
      <p className={css.hint}>{words.limit(max_job_usd)} <a href="#/settings/training">{words.changeLimit}</a></p>
      <div><Button type="submit" variant="primary" busy={busy} disabled={!complete} why={operator ? undefined : text.training.viewOnly}>{words.review}</Button></div>
      {why && <p className={css.bad} role="alert">{why}</p>}
      {review && <CostDialog plan={review.plan} note={review.note} onStart={() => void start()} onClose={() => setReview(null)} />}
    </form>
  );
}
