import { useState } from "react";
import { go } from "../../routes";
import { command, useRefusal } from "../../state/arm";
import { useStatus } from "../../state/panel";
import { loadModels, LOOKS, matches, modelName, modelRequest, policyOf, SECONDS, useChosen, useModels, type Model } from "../../state/models";
import { useRoundId } from "../../state/rounds";
import { text } from "../../text/en";
import { Button, EmptyState, Field, NumberField, Panel, Segmented } from "../../ui";
import { SceneControls } from "../operate/SceneControls";
import css from "../record/Record.module.css";
import { RoundList } from "./RoundList";
import { RoundPanel } from "./RoundPanel";

const words = text.run;
const MANY = 8; // from here on the list can be searched

function Options({ rows }: { rows: Model[] }) {
  return rows.map((row) => <option key={row.id} value={row.id}>{modelName(row)}</option>);
}

/** Nothing else shows it: the joint values are the same however the gripper sits on its wrist. */
function GripperTurn({ learned, locked }: { learned: number | null; locked: boolean }) {
  const now = useStatus((status) => (status.sim ? status.sim_gripper_turn : null), null);
  const refused = useRefusal("sim_gripper");
  if (learned === null || now === null || learned === now) return null;
  return <>
    <p className={css.refused}>{words.turned(learned, now)}</p>
    <div><Button size="s" disabled={locked} why={refused ?? undefined} onClick={() => void command("sim_gripper", { turn: learned })}>{words.turnIt(learned)}</Button></div>
  </>;
}

function Choice({ rows, locked }: { rows: Model[]; locked: boolean }) {
  const { id, row } = useChosen();
  const seconds = useModels((models) => models.seconds);
  const [find, setFind] = useState("");
  const found = rows.filter((one) => one.id === row?.id || matches(one, find));
  const fits = found.filter(({ problem }) => !problem);
  const others = found.filter(({ problem }) => problem);
  const scores = Object.entries(words.scores).map(([target, arm]) => {
    const tries = row?.tries.filter((one) => (one.target ?? "unknown") === target) ?? [];
    return { arm, all: tries.length, worked: tries.filter((one) => one.worked).length };
  }).filter(({ all }) => all);
  return (
    <Panel title={words.title} tone="glass">
      {rows.length > MANY && <Field label={words.find}><input type="search" value={find} disabled={locked} onChange={({ target }) => setFind(target.value)} /></Field>}
      <Field label={words.choose}>
        <select value={row?.id ?? ""} disabled={locked} onChange={({ target }) => { useModels.setState({ pick: target.value }); go(`run/${encodeURIComponent(target.value)}`); }}>
          {!row && <option value="" disabled>{id ?? ""}</option>}
          <Options rows={fits} />
          {others.length > 0 && <optgroup label={words.misfit}><Options rows={others} /></optgroup>}
        </select></Field>
      <fieldset className={css.plain} disabled={locked}>
        <NumberField label={words.seconds} unit="s" value={seconds} min={SECONDS[0]} max={SECONDS[1]} onChange={(value) => useModels.setState({ seconds: value })} />
      </fieldset>
      {scores.map(({ arm, worked, all }) => <p key={arm} className={css.fact}>{`${arm}: ${words.score(worked, all)}`}</p>)}
      <GripperTurn learned={row?.gripper_turn ?? null} locked={locked} />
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
  const round = useRoundId();
  return round === null ? <Free /> : <RoundPanel id={round} />;
}

function Free() {
  const rows = useModels((models) => models.rows);
  const failed = useModels((models) => models.failed);
  const locked = useStatus((status) => ["POLICY", "PARKING"].includes(status.state), false);
  const sim = useStatus((status) => status.sim, false);
  if (failed && !rows) return <Panel title={words.title} tone="glass"><p role="status" className={css.refused}>{words.listFailed}</p><div><Button size="s" onClick={() => void loadModels()}>{words.again}</Button></div></Panel>;
  if (!rows) return <Panel title={words.title} tone="glass"><p className={css.fact}>{words.reading}</p></Panel>;
  if (!rows.length) return <EmptyState title={words.title} text={words.none} action={<a href="#/training">{words.train}</a>} />;
  return <><Choice rows={rows} locked={locked} /><Settings locked={locked} /><RoundList models={rows} />{sim && <SceneControls />}</>;
}
