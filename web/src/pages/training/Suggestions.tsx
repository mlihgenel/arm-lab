import { useState } from "react";
import { dismissProposal, proposalLink, useAssistantList, type EpisodeLabel, type Proposal, type Verdict } from "../../state/assistant";
import { formatDay } from "../../state/datasetRules";
import { notify, useSession } from "../../state/panel";
import { useTraining } from "../../state/training";
import { text } from "../../text/en";
import { Button, Panel } from "../../ui";
import css from "./Suggestions.module.css";

const words = text.assistant.suggestions;
const VERDICTS: Verdict[] = ["completed", "failed", "cut_short", "unsure"];
const LOOK_LIMIT = 12;

function useTitle({ kind, dataset, steps, continue_from }: Proposal) {
  const model = useTraining(({ runs }) => runs.find(({ id }) => id === continue_from)?.dataset) ?? words.aModel;
  if (kind === "episode_review") return words.look(dataset ?? "");
  if (kind === "episode_labels") return words.labels(dataset ?? "");
  if (continue_from === null) return words.train(dataset ?? "", steps ?? 0);
  return dataset === null ? words.goOn(model, steps ?? 0) : words.tune(model, dataset, steps ?? 0);
}

function LabelSummary({ datasetId, labels }: { datasetId: string; labels: EpisodeLabel[] }) {
  const counts = VERDICTS
    .map((verdict) => [verdict, labels.filter((item) => item.verdict === verdict).length] as const)
    .filter(([, count]) => count > 0)
    .map(([verdict, count]) => `${count} ${words.verdict[verdict]}`)
    .join(", ");
  const toLook = labels.filter((item) => item.verdict !== "completed");
  const shown = toLook.slice(0, LOOK_LIMIT);
  const extra = toLook.length - shown.length;
  return <>
    {counts && <p className={css.counts}>{counts}</p>}
    {shown.length > 0 && (
      <span className={css.episodes}>
        {shown.map(({ episode }) => <a key={episode} href={`#/datasets/${encodeURIComponent(datasetId)}/episodes/${episode}`}>{words.episode(episode)}</a>)}
        {extra > 0 && <span className={css.more}>{words.andMore(extra)}</span>}
      </span>
    )}
  </>;
}

function Row({ row, onGone }: { row: Proposal; onGone: () => void }) {
  const { operator } = useSession();
  const [busy, setBusy] = useState(false);
  const title = useTitle(row);
  async function dismiss() {
    setBusy(true);
    try { await dismissProposal(row.id); } catch (error) { notify({ text: words.stays((error as Error).message), source: "training" }); }
    setBusy(false);
    onGone();
  }
  return (
    <li>
      <div className={css.what}>
        <strong>{title}</strong>
        <p className={css.why}>{row.reason}</p>
        {row.problem ? <p className={css.problem}>{row.problem}</p>
          : row.kind === "episode_labels" && row.labels?.length ? <LabelSummary datasetId={row.dataset_id ?? ""} labels={row.labels} />
            : row.episodes && (
              <span className={css.episodes}>{row.episodes.map((episode) => <a key={episode} href={`#/datasets/${encodeURIComponent(row.dataset_id ?? "")}/episodes/${episode}`}>{words.episode(episode)}</a>)}</span>)}
        <span className={css.by}>{words.by(row.by, formatDay(new Date(row.created_at * 1000).toISOString()))}</span>
      </div>
      <div className={css.do}>
        <Button size="s" variant="quiet" busy={busy} why={operator ? undefined : text.why.control} onClick={() => void dismiss()}>{words.dismiss}</Button>
        {!row.problem && row.kind === "training" && <a href={proposalLink(row)}>{words.review}</a>}
      </div>
    </li>
  );
}

/** What AI apps suggest. Nothing of it happens by itself. */
export function Suggestions() {
  const { rows, reload } = useAssistantList("proposals");
  if (!rows?.length) return null;
  return (
    <Panel title={words.title}>
      <ul className={css.list}>{rows.map((row) => <Row key={row.id} row={row} onGone={reload} />)}</ul>
    </Panel>
  );
}
