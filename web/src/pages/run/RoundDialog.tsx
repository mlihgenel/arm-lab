import { useState } from "react";
import { matches, modelName, SECONDS, useModels, type Model } from "../../state/models";
import { useStatus } from "../../state/panel";
import { makeRound } from "../../state/rounds";
import { text } from "../../text/en";
import { Button, Dialog, Field, NumberField } from "../../ui";
import record from "../record/Record.module.css";
import css from "./Round.module.css";

const words = text.round.form;
const MOST = 4;

export function RoundDialog({ rows, onClose }: { rows: Model[]; onClose: () => void }) {
  const { seconds: last, look } = useModels.getState();
  const [title, setTitle] = useState("");
  const [models, setModels] = useState<string[]>([]);
  const [find, setFind] = useState("");
  const [tries, setTries] = useState<number | null>(20);
  const [seconds, setSeconds] = useState(last);
  const [blind, setBlind] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const sim = useStatus((status) => status.sim, false);
  const unknown = useStatus((status) => status.sim && !status.sim_scene_id, false);
  const pick = (id: string) => setModels(models.includes(id) ? models.filter((one) => one !== id) : [...models, id]);
  const ready = title.trim() && models.length && tries !== null && seconds !== null && !unknown;
  async function make() {
    if (!ready || tries === null || seconds === null) return;
    setBusy(true);
    const places = Array.from({ length: tries }, (_, i) => i + 1);
    const problem = await makeRound({ title: title.trim(), models, places, seconds, look_every_s: Number(look), blind: blind && models.length > 1 });
    setBusy(false);
    if (problem) setError(problem); else onClose();
  }
  return (
    <Dialog title={words.title} onClose={onClose} actions={<>
      <Button onClick={onClose}>{words.cancel}</Button>
      <Button variant="primary" busy={busy} disabled={!ready} onClick={() => void make()}>{words.make}</Button></>}>
      <div className={css.form}>
        {unknown && <p role="status" className={record.refused}>{words.connect}</p>}
        <Field label={words.name}><input type="text" maxLength={80} value={title} onChange={({ target }) => setTitle(target.value)} /></Field>
        <fieldset className={record.plain}>
          <legend className={css.legend}>{words.models}</legend>
          {rows.length > 3 && <Field label={text.run.find}><input type="search" value={find} onChange={({ target }) => setFind(target.value)} /></Field>}
          <div className={css.models}>
            {rows.filter((row) => matches(row, find) || models.includes(row.id)).map((row) => {
              const why = row.problem ?? (row.downloaded ? "" : words.far);
              return <label key={row.id} className={record.check}><input type="checkbox" checked={models.includes(row.id)} disabled={Boolean(why) || (models.length >= MOST && !models.includes(row.id))} onChange={() => pick(row.id)} />
                <span>{modelName(row)}{why && <small>{why}</small>}</span></label>;
            })}
          </div>
        </fieldset>
        <div className={css.two}>
          <NumberField label={words.tries} value={tries} min={1} max={100} whole onChange={setTries} />
          <NumberField label={words.seconds} unit="s" value={seconds} min={SECONDS[0]} max={SECONDS[1]} onChange={setSeconds} />
        </div>
        <p className={record.fact}>{sim ? words.placesSim : words.placesReal(tries ?? 0)} {models.length > 0 && tries !== null && words.total(tries * models.length)} {(tries ?? 20) < 20 && words.few}</p>
        {models.length > 1 && <label className={record.check}><input type="checkbox" checked={blind} onChange={() => setBlind(!blind)} /><span>{words.blind}</span></label>}
        {error && <p role="alert" className={record.refused}>{error}</p>}
      </div>
    </Dialog>
  );
}
