import { Check, ChevronRight, LoaderCircle, TriangleAlert } from "lucide-react";
import { useEffect, useState } from "react";
import { answerMove, ask, cardsOf, experimentOf, newChat, useChat, type Card as CardShown, type ShownTurn, type Step } from "../state/chat";
import { putSceneBack } from "../state/arm";
import { useSession, useStatus } from "../state/panel";
import { text } from "../text/en";
import { Button } from "../ui";
import { Card } from "./Card";
import { Woken } from "./Experiment";
import { Facts, useStepFacts } from "./facts";
import css from "./Chat.module.css";
import { useTurnAboutLabel } from "./screenAbout";
import { Words } from "./Words";

const words = text.chat;
const HIDDEN = /\b(?:hf_|sk-|armlab_)\*\*\*/; // armlab.jobs.mask_keys

/** Seconds since this step is seen here: the clock of the agent can be another one. */
function useSeconds(on: boolean) {
  const [seconds, setSeconds] = useState(0);
  useEffect(() => {
    if (!on) return;
    const timer = setInterval(() => setSeconds((before) => before + 1), 1000);
    return () => clearInterval(timer);
  }, [on]);
  return seconds;
}
function StepRow({ step, over }: { step: Step; over: boolean }) {
  const goes = step.ok === null && !over, failed = step.ok === false;
  const [opened, setOpen] = useState<boolean>();
  const open = opened ?? (step.tool === "panel_open" || (failed && step.tool === "arm_stop")); // keep the page link visible, and never hide an unconfirmed stop
  const waited = useSeconds(goes);
  const undo = useStatus((status) => ["IDLE", "DISCONNECTED"].includes(status.state) && (!status.switch || ["done", "failed"].includes(status.switch.step)) ? status.sim_scene_undo : null, null);
  const { operator } = useSession();
  const [undoing, setUndoing] = useState(false);
  let stepUndo: string | null = null;
  if (step.ok && ["sim_try_scene", "sim_use_scene"].includes(step.tool)) {
    try { stepUndo = JSON.parse(step.came).undo ?? null; } catch { /* a short result */ }
  }
  const facts = useStepFacts(step), link = step.link?.startsWith("/#/") ? step.link.slice(1) : "";
  const more = facts.length > 0 || failed || link !== "";
  const Icon = goes ? LoaderCircle : failed || step.ok === null ? TriangleAlert : Check;
  return (
    <div className={css.step} data-state={goes ? "goes" : failed || step.ok === null ? "failed" : "done"}>
      <button type="button" aria-expanded={more ? open : undefined} disabled={!more} onClick={() => setOpen(!open)}>
        <Icon size={16} strokeWidth={2} aria-hidden />
        <span className={css.did}>{words.tool(step.tool, !goes)}</span>{" "}
        <span className={css.quiet}>{goes ? words.step.seconds(waited) : failed ? words.step.failed : words.step.seconds(step.s ?? 0)}</span>
        {more && <ChevronRight size={16} aria-hidden className={css.turns} />}
      </button>
      {undo && undo === stepUndo && operator && <Button size="s" variant="quiet" busy={undoing} onClick={async () => { setUndoing(true); await putSceneBack(undo); setUndoing(false); }}>{text.sim.putBack}</Button>}
      {open && more && <div className={css.detail}>
        {facts.length > 0 && <Facts rows={facts} />}
        {failed && <span className={css.quiet}>{step.why || words.step.why}</span>}
        {link && <a href={link}>{words.step.open}</a>}
      </div>}
    </div>
  );
}

function Move() {
  const { operator } = useSession();
  const locked = useStatus((status) => status.state === "ESTOP", false);
  const [busy, setBusy] = useState(false);
  const act = async (yes: boolean) => { setBusy(true); await answerMove(yes); setBusy(false); };
  const why = operator ? undefined : text.why.control;
  return (
    <div role="group" aria-label={words.move.title} className={css.card} data-open>
      <strong>{words.move.title}</strong><p className={css.quiet}>{locked ? words.move.locked : words.move.note}</p>
      <div className={css.buttons}>
        <Button variant="primary" disabled={busy || locked} why={why} tucked onClick={() => void act(true)}>{words.move.allow}</Button>
        <Button disabled={busy} why={why} tucked onClick={() => void act(false)}>{words.move.notNow}</Button>
      </div>
    </div>
  );
}

/** How it ended, when it did not simply end, and what helps. */
function Ended({ turn, last }: { turn: ShownTurn; last: boolean }) {
  const { operator } = useSession();
  const { how, error } = turn;
  if (!how || how === "done") return null;
  const said = error === "unsaved" ? words.ended.unsaved : how === "limit" ? words.ended.limit[error ?? ""] ?? words.ended.failed
    : how === "provider" ? words.ended.provider[error ?? ""] ?? words.ended.provider.down : words.ended[how];
  const fresh = how === "history" || error === "context";
  return (
    <div className={css.ended} data-tone={how === "cancelled" ? undefined : "warn"}><p>{said}</p>
      {last && operator && (fresh ? <Button size="s" onClick={newChat}>{words.newChat}</Button>
        : error === "month" ? <a href="#/settings/assistant">{words.ended.limits}</a>
        : (how === "provider" || how === "failed") && error !== "unsaved" && error !== "money" && error !== "other" ? <Button size="s" onClick={() => void ask(turn.text)}>{words.ended.again}</Button> : null)}
      {how === "key" && last && <code className={css.command}>{words.setup.newKey}</code>}
    </div>
  );
}

export function Turn({ turn, cards, last, asks, chat }: { turn: ShownTurn; cards: CardShown[]; last: boolean; asks: boolean; chat: string }) {
  const goes = turn.how === null;
  const placed = new Set(turn.items.map((item) => (item.kind === "step" ? item.card : undefined)));
  const thinks = goes && !asks && !turn.stopping && turn.items.at(-1)?.kind !== "text" && !turn.items.some((item) => item.kind === "step" && item.ok === null);
  const aboutLabel = useTurnAboutLabel(turn.about);
  return <>
    {aboutLabel && <span className={css.turnAbout}>{words.aboutChip.prefix} {aboutLabel}</span>}
    {experimentOf(turn.text) ? <Woken message={turn.text} /> : <div className={css.mine}><span className="visually-hidden">{words.you}: </span>{turn.text}</div>}
    {HIDDEN.test(turn.text) && <p className={css.quiet}>{words.hidden}</p>}
    {turn.items.map((item, i) => {
      if (item.kind === "text") return <Words key={i} text={item.text} />;
      const card = cards.find(({ id }) => id === item.card);
      return <div key={i} className={css.group}><StepRow step={item} over={!goes} />{card && <Card card={card} chat={chat} />}</div>;
    })}
    {cards.filter(({ id }) => !placed.has(id)).map((card) => <Card key={card.id} card={card} chat={chat} />)}
    {asks && <Move />}
    {thinks && <p className={css.thinks}><LoaderCircle size={16} strokeWidth={2} aria-hidden />{words.thinking}</p>}
    <Ended turn={turn} last={last} />
  </>;
}
/** For the parts that only look: whether a person has to decide something in the open chat. */
export const useWaits = () => useChat((chat) => Boolean(chat.now?.turn?.question) || Object.values(cardsOf(chat)).some(({ outcome, changed }) => outcome === null && !changed));
