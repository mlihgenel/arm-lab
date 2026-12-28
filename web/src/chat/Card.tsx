import { useEffect } from "react";
import { decide, useChat, type Card as Shown } from "../state/chat";
import { loadModels, modelName, useModels } from "../state/models";
import { useSession } from "../state/panel";
import { text } from "../text/en";
import { Button } from "../ui";
import css from "./Chat.module.css";

const words = text.chat.card;
/** The form of a paid training, filled in with this card. It is approved there. */
export function trainingLink({ id, body }: Shown, chat: string) {
  const { dataset, dataset_id, continue_from } = body as Record<string, string | null>;
  const [kind, from] = continue_from === null ? ["dataset", dataset_id] : [dataset === null ? "resume" : "finetune", continue_from];
  return `#/training/new/${kind}/${encodeURIComponent(from ?? "")}/chat-${chat}-${id}`;
}

const shown = (value: unknown) => (typeof value === "number" ? value.toLocaleString("en-US") : String(value));
function useFacts({ kind, body }: Shown): [string, string][] {
  const rows = useModels((models) => models.rows);
  const wants = kind === "exam" && !rows;
  useEffect(() => { if (wants) void loadModels(); }, [wants]);
  const models = ((body.models as string[] | undefined) ?? []).map((id) => { const row = rows?.find((one) => one.id === id); return row ? modelName(row) : id; });
  const scene = body.scene as { objects?: { id?: string }[] } | undefined;
  const all: Record<Shown["kind"], Record<string, unknown>> = {
    episodes: { dataset: body.name, scene: body.scene, episodes: body.episodes, variation: text.chat.card.variety[body.variation as string] },
    exam: { models: models.join(", "), scene: body.scene, places: body.places },
    training: { dataset: body.dataset, continue_from: body.continue_from, steps: body.steps, batch_size: body.batch_size },
    scene_change: { name: body.name, objects: scene?.objects?.map(({ id }) => id).filter(Boolean).join(", ") },
  };
  return Object.entries(all[kind]).filter(([, value]) => value !== null && value !== undefined && value !== "").map(([name, value]) => [words.facts[name]!, shown(value)]);
}

/** What the assistant wants to begin. It begins only when a person presses it here. */
export function Card({ card, chat }: { card: Shown; chat: string }) {
  const { operator } = useSession();
  const busy = useChat(({ deciding }) => deciding.includes(card.id));
  const why = useChat(({ cardWhy }) => cardWhy[card.id]);
  const facts = useFacts(card);
  const { kind, outcome, job, body, changed } = card;
  const locked = operator ? undefined : text.why.control;
  const follow = outcome !== "started" || !job ? "" : kind === "training" ? `#/training/run/${encodeURIComponent(job)}` : `#/activity/${encodeURIComponent(job)}`;
  const link = kind === "training" && !changed && operator;
  return (
    <div role="group" aria-label={card.title} className={css.card} data-open={outcome === null || undefined}>
      <span className={css.kind}>{words.kinds[kind]}{outcome === null && <em>{words.waits}</em>}</span>
      <strong>{card.title}</strong>
      <dl>{facts.map(([name, value]) => <div key={name}><dt>{name}</dt><dd>{value}</dd></div>)}</dl>
      {typeof body.reason === "string" && <p>{body.reason}</p>}
      {outcome === null ? <>
        <p className={css.quiet}>{changed ? words.changedNow : kind === "training" ? words.price : kind === "scene_change" ? words.replaces : words.free}</p>
        <div className={css.buttons}>
          {link ? <a className={css.go} href={trainingLink(card, chat)}>{words.start[kind]}</a>
            : <Button variant="primary" busy={busy} disabled={changed} why={locked} tucked onClick={() => void decide(card.id, "started")}>{words.start[kind]}</Button>}
          <Button disabled={busy} why={locked} tucked onClick={() => void decide(card.id, "declined")}>{words.notNow}</Button>
        </div>
      </> : <p className={css.outcome} data-tone={outcome === "started" ? "ok" : undefined}><span>{words.outcome[outcome]}</span>
        {follow && <a href={follow}>{words.follow}</a>}{outcome === "starting" && <a href="#/activity">{words.activity}</a>}</p>}
      {why && <p className={css.bad} role="alert">{why}</p>}
    </div>
  );
}
