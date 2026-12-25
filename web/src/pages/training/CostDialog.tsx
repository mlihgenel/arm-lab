import type { Plan } from "../../state/training";
import { text } from "../../text/en";
import { Button, Dialog } from "../../ui";
import { Facts } from "./RunDetail";
import css from "./Training.module.css";

const words = text.training.cost;
/** The question before money is spent. The button names the most that it can cost. */
export function CostDialog({ plan, note, onStart, onClose }: { plan: Plan; note: string; onStart: () => void; onClose: () => void }) {
  const short = (commit: string | null) => (commit ? ` (${commit.slice(0, 7)})` : "");
  const origin = plan.parent_model ? [[plan.start === "resume" ? words.goesOn(plan.base_step) : words.startsFrom, plan.parent_model + short(plan.parent_revision), true] as [string, string, boolean]] : [];
  return (
    <Dialog title={words.title} onClose={onClose} actions={<><Button onClick={onClose}>{words.cancel}</Button><Button variant="primary" onClick={onStart}>{words.approve(plan.max_usd)}</Button></>}>
      <div className={css.section}>
        {note && <p className={css.warn} role="status">{note}</p>}
        <p className={css.cost}>{words.most(plan.max_usd)}</p>
        <p className={css.hint}>{words.note(plan.minutes)}</p>
        <Facts rows={[[words.account, plan.account], ...origin, [words.data, `${plan.dataset}${short(plan.revision)}, ${words.size(plan.episodes, plan.frames)}`, true],
          [words.recipe, words.recipeText(plan.steps, plan.base_step, plan.batch_size)], [words.machine, plan.hardware], [words.model, plan.output, true]]} />
        {plan.local_changes && <p className={css.warn}>{words.changed}</p>}
        {plan.maybe_running?.length ? <p className={css.bad}>{words.maybe(plan.maybe_running.join(", "))}</p> : null}
        <p className={css.hint}>{words.login}</p>
      </div>
    </Dialog>
  );
}
