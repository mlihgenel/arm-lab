import { useState } from "react";
import { amount, saveLimit, setLimit, useSettings } from "../../state/settings";
import { text } from "../../text/en";
import { Button, Dialog, Field, Panel } from "../../ui";
import type { Part } from "./DeviceSections";
import { Said } from "./SaveBar";
import css from "./Settings.module.css";

const words = text.settings;
export function TrainingLimit({ data, operator }: Part) {
  const { limit, busy, failed } = useSettings();
  const { max_job_usd: saved, revision, error } = data.training;
  const [asked, setAsked] = useState<{ to: string; revision: string | null } | null>(null);
  const shown = limit ?? saved ?? "", next = amount(shown);
  const changed = limit !== null && Number(limit) !== Number(saved);
  const off = !operator || failed || busy !== null || error !== null;
  return (
    <Panel title={words.sections.training}>
      <p className={css.hint}>{words.limitHint}</p>
      {error && <p role="alert" className={css.bad}>{error}</p>}
      {!operator && <p className={css.note}>{text.why.control}</p>}
      <Field label={words.limit} unit="$" error={next === null && !error ? words.limitBad : undefined}>
        <input type="text" inputMode="decimal" value={shown} disabled={off} onChange={({ target }) => setLimit(target.value === saved ? null : target.value)} /></Field>
      <div className={css.save}>
        <Button variant={off || !changed || !next ? "default" : "primary"} disabled={off || !changed || !next}
          onClick={() => (Number(next) > Number(saved) ? setAsked({ to: next!, revision }) : void saveLimit(next!, revision, false))}>{busy === "training" ? words.saving : words.save}</Button>
        {limit !== null && <Button variant="quiet" disabled={busy !== null} onClick={() => setLimit(null)}>{words.discard}</Button>}
        <Said place="training" />
      </div>
      {asked && (
        <Dialog title={words.raiseTitle} onClose={() => setAsked(null)} actions={<><Button onClick={() => setAsked(null)}>{words.cancel}</Button>
          <Button variant="primary" disabled={off} onClick={() => { void saveLimit(asked.to, asked.revision, true); setAsked(null); }}>{words.raise(asked.to)}</Button></>}>
          <p>{words.raiseText(saved ?? "0", asked.to)}</p>
        </Dialog>
      )}
    </Panel>
  );
}
