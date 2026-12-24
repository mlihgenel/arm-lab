import { useState } from "react";
import { go } from "../../routes";
import { useStatus } from "../../state/panel";
import { loadModels, LOOKS, modelRequest, policyOf, SECONDS, useChosen, useModels, type Model } from "../../state/models";
import { text } from "../../text/en";
import { Button, EmptyState, Field, NumberField, Panel, Segmented } from "../../ui";
import { SceneControls } from "../operate/SceneControls";
import css from "../record/Record.module.css";

const words = text.run;
const name = ({ dataset, steps, finished_at }: Model) => (dataset === null ? words.practice : words.model(dataset, steps ?? 0, finished_at));

function Options({ rows }: { rows: Model[] }) {
  return rows.map((row) => <option key={row.id} value={row.id}>{name(row)}</option>);
}

function Choice({ rows, locked }: { rows: Model[]; locked: boolean }) {
  const { id, row } = useChosen();
  const seconds = useModels((models) => models.seconds);
  const fits = rows.filter(({ problem }) => !problem);
  const others = rows.filter(({ problem }) => problem);
  const worked = row?.tries.filter((attempt) => attempt.worked).length ?? 0;
  return (
    <Panel title={words.title} tone="glass">
      <Field label={words.choose}>
        <select value={row?.id ?? ""} disabled={locked} onChange={({ target }) => { useModels.setState({ pick: target.value }); go(`run/${encodeURIComponent(target.value)}`); }}>
          {!row && <option value="" disabled>{id ?? ""}</option>}
          <Options rows={fits} />
          {others.length > 0 && <optgroup label={words.misfit}><Options rows={others} /></optgroup>}
        </select></Field>
      <fieldset className={css.plain} disabled={locked}>
        <NumberField label={words.seconds} unit="s" value={seconds} min={SECONDS[0]} max={SECONDS[1]} onChange={(value) => useModels.setState({ seconds: value })} />
      </fieldset>
      {row && row.tries.length > 0 && <p className={css.fact}><strong>{words.score(worked, row.tries.length)}</strong> {words.scoreNote}</p>}
      {row && !row.calibration_known && <p className={css.refused}>{words.unchecked}</p>}
    </Panel>
  );
}

function Settings({ locked }: { locked: boolean }) {
  const look = useModels((models) => models.look);
  const { id } = useChosen();
  const held = useStatus((status) => status.policy?.model ?? null, null);
  const operator = useStatus((status) => status.operator, false);
  const device = useStatus((status) => policyOf(status, id)?.device ?? null, null);
  const answers = useStatus((status) => policyOf(status, id)?.answer_ms ?? null, null);
  const [busy, setBusy] = useState(false);
  async function release() {
    setBusy(true);
    if (await modelRequest("unload")) useModels.setState({ pick: id });
    setBusy(false);
  }
  return (
    <Panel title={words.more} tone="glass" collapsible closed>
      <Segmented label={words.look} value={look} disabled={locked} options={LOOKS.map((value) => ({ value, label: words.lookOption(value) }))} onChange={(value) => useModels.setState({ look: value })} />
      <p className={css.fact}>{words.look} {words.lookNote}</p>
      {device && <p className={css.fact}>{words.computer(device, answers)}</p>}
      {held && <div><Button size="s" busy={busy} disabled={!operator || locked} onClick={() => void release()}>{words.unload}</Button></div>}
    </Panel>
  );
}

export function RunPanel() {
  const rows = useModels((models) => models.rows);
  const failed = useModels((models) => models.failed);
  const locked = useStatus((status) => ["POLICY", "PARKING"].includes(status.state), false);
  const sim = useStatus((status) => status.sim, false);
  if (failed && !rows) return <Panel title={words.title} tone="glass"><p role="status" className={css.refused}>{words.listFailed}</p><div><Button size="s" onClick={() => void loadModels()}>{words.again}</Button></div></Panel>;
  if (!rows) return <Panel title={words.title} tone="glass"><p className={css.fact}>{words.reading}</p></Panel>;
  if (!rows.length) return <EmptyState title={words.title} text={words.none} action={<a href="/#/training">{words.train}</a>} />;
  return <><Choice rows={rows} locked={locked} /><Settings locked={locked} />{sim && <SceneControls />}</>;
}
