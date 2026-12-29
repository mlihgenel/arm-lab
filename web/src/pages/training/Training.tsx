import { ArrowLeft, Plus } from "lucide-react";
import { useMemo } from "react";
import { go } from "../../routes";
import { loadTraining, useTraining, useWatchTraining } from "../../state/training";
import { isModel } from "../../state/trainingRules";
import { text } from "../../text/en";
import { Button, EmptyState, Segmented } from "../../ui";
import { Compare } from "./Compare";
import { Experiments } from "./Experiments";
import { ModelDetail } from "./ModelDetail";
import { NewTraining } from "./NewTraining";
import { RunDetail } from "./RunDetail";
import { ModelList, RunList } from "./RunList";
import { Suggestions } from "./Suggestions";
import css from "./Training.module.css";

const words = text.training;
/** `#/training`, `…/run/<id>`, `…/models`, `…/model/<id>`, `…/experiments/<id>`, `…/compare/<id>,<id>` and `…/new/<kind>/<id>`, which may end with the id of a suggestion. */
export default function Training({ parts: [view = "", id, from, suggestion] }: { parts: string[] }) {
  useWatchTraining();
  const { runs, loaded, failed, unknown } = useTraining();
  const asked = useMemo(() => (id ?? "").split(",").filter(Boolean), [id]);
  const fresh = <Button variant={view ? "default" : "primary"} icon={Plus} onClick={() => go("training/new")}>{words.new}</Button>;
  const error = failed && (
    <p className={css.error} role="status"><span>{words.error}{runs.length > 0 && ` ${words.oldList}`}</span><Button size="s" onClick={() => void loadTraining()}>{words.tryAgain}</Button></p>
  );
  if (view === "new" || view === "compare") {
    return (
      <div className={css.page}>
        <div><Button size="s" variant="quiet" icon={ArrowLeft} onClick={() => go("training")}>{words.back}</Button></div>
        {error}
        {view === "new" ? <NewTraining kind={id} id={from} suggestion={suggestion} /> : !loaded && !failed && !runs.length ? <p className={css.hint} role="status">{words.loading}</p> : <Compare ids={asked} />}
      </div>
    );
  }
  const experiments = view === "experiments";
  const models = view === "models" || view === "model";
  const one = runs.find((run) => run.id === id && (view !== "model" || isModel(run)));
  return (
    <div className={css.page}>
      <div className={css.bar}>
        <Segmented label={words.view} value={experiments ? "experiments" : models ? "models" : "runs"} onChange={(next) => go(next === "runs" ? "training" : `training/${next}`)}
          options={[{ value: "runs", label: words.views.runs }, { value: "models", label: words.views.models }, { value: "experiments", label: words.views.experiments }]} />
        {fresh}
      </div>
      {experiments ? <Experiments id={id} /> : <>
      {error}
      {!view && <Suggestions />}
      {!runs.length && !failed && (loaded ? <EmptyState title={words.empty} text={words.emptyText} action={<Button onClick={() => go("training/new")}>{words.new}</Button>} /> : <p className={css.hint} role="status">{words.loading}</p>)}
      {runs.length > 0 && (
        <div className={css.grid}>
          <div className={css.side}>
            {models ? <ModelList runs={runs} open={id ?? null} /> : <RunList runs={runs} open={id ?? null} />}
            <p className={css.hint}>{words.about}</p>
            {unknown > 0 && <p className={css.hint}>{words.unread(unknown)}</p>}
          </div>
          {one ? view === "model" ? <ModelDetail key={one.id} run={one} /> : <RunDetail key={one.id} run={one} />
            : <p className={css.empty}>{!id ? models ? words.pickModel : words.pick : loaded ? words.gone : words.loading}</p>}
        </div>
      )}
      {!runs.length && loaded && id && <p className={css.hint}>{words.gone}</p>}
      </>}
    </div>
  );
}
