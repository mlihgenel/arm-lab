import { useEffect, useState } from "react";
import { go } from "../../routes";
import { loadModels, useModels } from "../../state/models";
import { usePanel, useSession } from "../../state/panel";
import { loadRounds, useRounds } from "../../state/rounds";
import { useModelNow, useTraining, type Run } from "../../state/training";
import { finished, lacks, originOf, recentTime } from "../../state/trainingRules";
import { text } from "../../text/en";
import { Button, StatusDot } from "../../ui";
import { ExamDialog } from "../run/ExamDialog";
import { Facts } from "./RunDetail";
import css from "./Training.module.css";

const words = text.training;
export function ModelDetail({ run }: { run: Run }) {
  useModelNow(run.id);
  const now = useTraining((training) => training.now);
  const parent = useTraining(({ runs }) => (run.parent_model ? runs.find(({ output }) => output === run.parent_model) : undefined));
  const models = useModels((state) => state.rows);
  const { operator } = useSession();
  const [testing, setTesting] = useState(false);
  const done = finished(run), id = encodeURIComponent(run.id), facts = words.facts;
  const why = (kind: "resume" | "finetune") => (operator ? lacks(run, now, kind) : words.viewOnly) || undefined;
  return (
    <article className={css.panel}>
      <header className={css.line}><h2 className={css.name}>{run.output}</h2><StatusDot tone={done ? "ok" : "off"} label={done ? words.model.finished : words.model.cut(run.checkpoint_step ?? 0)} /></header>
      <div className={css.actions}>
        {done && <Button variant="primary" onClick={() => go(`run/${id}`)}>{words.model.run}</Button>}
        {done && <Button why={!operator ? words.viewOnly : undefined} onClick={() => setTesting(true)}>{text.exam.button}</Button>}
        <Button why={why("resume")} onClick={() => go(`training/new/resume/${id}`)}>{words.model.further}</Button>
        <Button why={why("finetune")} tucked={why("finetune") === why("resume")} onClick={() => go(`training/new/finetune/${id}`)}>{words.model.other}</Button>
      </div>
      {testing && <ExamDialog rows={models ?? []} initialModel={run.id} onClose={() => setTesting(false)} />}
      <Results id={run.id} />
      <section className={css.section}>
        <h3>{words.details}</h3>
        <Facts rows={[
          [facts.steps, done ? run.steps : run.checkpoint_step], [facts.loss, run.loss], [facts.data, run.dataset_repo, true], [facts.revision, run.revision.slice(0, 7), true],
          [facts.origin, originOf(run)], [facts.version, run.output_revision?.slice(0, 7) ?? null, true], [facts.started, recentTime(run.created_at)],
        ]} />
        <p className={css.line}>
          <a href={`#/training/run/${id}`}>{words.itsTraining}</a>
          {parent && <a href={`#/training/model/${encodeURIComponent(parent.id)}`}>{parent.output}</a>}
          <a href={run.output_url} target="_blank" rel="noopener noreferrer">{words.onHub}</a>
        </p>
      </section>
    </article>
  );
}
/** How the model did: all its tries by arm, and the rounds that it was in. A blind round tells nothing before it is over. */
function Results({ id }: { id: string }) {
  const link = usePanel((panel) => panel.link);
  const models = useModels((state) => state.rows), rounds = useRounds((state) => state.rows);
  const failed = useModels((state) => state.failed), roundsFailed = useRounds((state) => state.failed);
  useEffect(() => { if (link === "open") void Promise.all([loadModels(), loadRounds()]); }, [link, id]);
  const tries = models?.find((row) => row.id === id)?.tries ?? [];
  const arms = [...new Set(tries.map(({ target }) => target ?? "unknown"))].map((arm) => tries.filter(({ target }) => (target ?? "unknown") === arm));
  const its = (rounds ?? []).flatMap((round) => { const result = round.results?.[id]; return result ? [{ ...round, result }] : []; });
  return (
    <section className={css.section}>
      <h3>{words.model.tries}</h3>
      {arms.length ? <Facts rows={arms.map((of) => [text.run.scores[of[0]!.target ?? "unknown"] ?? text.run.scores.unknown!, text.run.score(of.filter(({ worked }) => worked).length, of.length)])} />
        : models && <p className={css.hint}>{words.model.noTries}</p>}
      <h3>{words.model.rounds}</h3>
      {its.length ? <ul className={css.rounds}>{its.map((round) => <li key={round.id}><a href={`#/run/round/${encodeURIComponent(round.id)}`}>{round.title}</a>
        <span className={css.hint}>{text.run.scores[round.target]}{round.by === "exam" && ` · ${text.exam.auto}`}</span><span>{text.round.row(round.result.worked, round.result.total)}</span></li>)}</ul>
        : rounds && <p className={css.hint}>{words.model.noRounds}</p>}
      {(failed || roundsFailed) && <p className={css.bad} role="status">{words.model.resultsOld}</p>}
    </section>
  );
}
