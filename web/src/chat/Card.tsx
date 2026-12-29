import { decide, trainingSource, useChat, type Card as Shown } from "../state/chat";
import { useSession } from "../state/panel";
import { text } from "../text/en";
import { Button } from "../ui";
import css from "./Chat.module.css";
import { Facts, useCardFacts } from "./facts";

const words = text.chat.card;
/** The form of a paid training, filled in with this card. It is approved there. */
export function trainingLink({ id, body }: Shown, chat: string) {
  const [kind, from] = trainingSource(body as unknown as Parameters<typeof trainingSource>[0]);
  return `#/training/new/${kind}/${encodeURIComponent(from)}/chat-${chat}-${id}`;
}

/** What to know before saying yes. It stops nothing. */
export const Warnings = ({ of }: { of: string[] | undefined }) => (of?.length ? <div className={css.warnings}><strong>{words.warnings}</strong><ul aria-label={words.warnings}>{of.map((one) => <li key={one}>{one}</li>)}</ul></div> : null);

/** What the assistant wants to begin. It begins only when a person presses it here. */
export function Card({ card, chat }: { card: Shown; chat: string }) {
  const { operator } = useSession();
  const busy = useChat(({ deciding }) => deciding.includes(card.id));
  const why = useChat(({ cardWhy }) => cardWhy[card.id]);
  const facts = useCardFacts(card);
  const { kind, outcome, job, body, changed } = card;
  const locked = operator ? undefined : text.why.control;
  const follow = outcome !== "started" ? "" : kind === "experiment" ? "#/training/experiments" : !job ? "" : kind === "training" ? `#/training/run/${encodeURIComponent(job)}` : `#/activity/${encodeURIComponent(job)}`;
  const training = kind === "training", link = training && !changed && !busy && operator;
  return (
    <div role="group" aria-label={card.title} className={css.card} data-open={outcome === null || undefined}>
      <span className={css.kind}>{words.kinds[kind]}{outcome === null && <em>{words.waits}</em>}</span>
      <strong>{card.title}</strong>
      <Facts rows={facts} />
      {typeof body.reason === "string" && <p>{body.reason}</p>}
      {outcome === null && <Warnings of={card.warnings} />}
      {outcome === null ? <>
        <p className={css.quiet}>{changed ? words.changedNow : kind === "training" ? words.price : kind === "experiment" ? words.plan : kind === "scene_change" ? (body.keep && !body.replaces ? text.sim.keepNewNote : words.replaces) : words.free}</p>
        <div className={css.buttons}>
          {link ? <a className={css.go} href={trainingLink(card, chat)}>{words.start[kind]}</a>
            : <Button variant="primary" busy={busy && !training} disabled={changed || training} why={locked} tucked onClick={() => void decide(card.id, "started")}>{kind === "scene_change" && body.keep ? (body.replaces ? text.sim.replace : text.sim.keepNew) : words.start[kind]}</Button>}
          <Button disabled={busy} why={locked} tucked onClick={() => void decide(card.id, "declined")}>{words.notNow}</Button>
        </div>
      </> : <p className={css.outcome} data-tone={outcome === "started" ? "ok" : undefined}><span>{words.outcome[outcome]}</span>
        {follow && <a href={follow}>{kind === "experiment" ? text.experiments.openIt : words.follow}</a>}{outcome === "starting" && <a href="#/activity">{words.activity}</a>}</p>}
      {why && <p className={css.bad} role="alert">{why}</p>}
    </div>
  );
}
