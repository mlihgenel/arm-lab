import { go } from "../../routes";
import { clearPicked, COMPARE, isActive, togglePicked, useTraining, type Run } from "../../state/training";
import { finished, isModel, problemOf, progressOf } from "../../state/trainingRules";
import { formatDay } from "../../state/datasets";
import { text } from "../../text/en";
import { Button, Progress, StatusDot } from "../../ui";
import css from "./Training.module.css";

const words = text.training;
const path = (kind: "run" | "model", id: string) => `#/training/${kind}/${encodeURIComponent(id)}`;

export function RunList({ runs, open }: { runs: Run[]; open: string | null }) {
  const all = useTraining((training) => training.picked);
  const picked = all.filter((id) => runs.some((run) => run.id === id));
  return (
    <>
      <ul className={css.list} aria-label={words.list}>
        {runs.map((run) => {
          const how = progressOf(run), problem = problemOf(run), chosen = picked.includes(run.id);
          return (
            <li key={run.id} data-open={run.id === open || undefined}>
              {run.loss_step !== null
                ? <input type="checkbox" className={css.check} checked={chosen} disabled={!chosen && picked.length >= COMPARE[1]} title={!chosen && picked.length >= COMPARE[1] ? words.compare.full : undefined}
                  aria-label={words.compare.choose(run.dataset)} onChange={() => togglePicked(run.id)} />
                : <span className={css.check} />}
              <div className={css.item}>
                <div className={css.line}><a href={path("run", run.id)} aria-current={run.id === open || undefined}>{run.dataset}</a>
                  <StatusDot tone={how.tone} label={words.states[run.state] ?? run.state} /><span className={css.date}>{formatDay(run.created_at)}</span></div>
                {how.bar ? <Progress value={how.value} label={how.text} /> : <span className={css.hint}>{how.text}</span>}
                {problem && <span className={isActive(run) && !run.loss_broken ? css.warn : css.bad}>{problem}</span>}
              </div>
            </li>
          );
        })}
      </ul>
      <div className={css.actions}>
        {picked.length >= COMPARE[0] && <Button onClick={() => go(`training/compare/${picked.map(encodeURIComponent).join(",")}`)}>{words.compare.button(picked.length)}</Button>}
        {picked.length > 0 && <Button variant="quiet" onClick={clearPicked}>{words.compare.clear}</Button>}
        {picked.length < COMPARE[0] && runs.length > 1 && <span className={css.hint}>{words.compare.hint}</span>}
      </div>
    </>
  );
}
export function ModelList({ runs, open }: { runs: Run[]; open: string | null }) {
  const models = runs.filter(isModel);
  if (!models.length) return <p className={css.hint}>{words.noModels}</p>;
  return (
    <ul className={css.list} aria-label={words.views.models}>
      {models.map((run) => (
        <li key={run.id} data-open={run.id === open || undefined}>
          <div className={css.item}>
            <div className={css.line}><a href={path("model", run.id)} aria-current={run.id === open || undefined}>{run.output}</a><span className={css.date}>{formatDay(run.created_at)}</span></div>
            <span className={css.hint}>{[finished(run) ? words.model.finished : words.model.cut(run.checkpoint_step!), run.dataset, words.step(finished(run) ? run.steps : run.checkpoint_step!, run.steps)].join(" · ")}</span>
          </div>
        </li>
      ))}
    </ul>
  );
}
