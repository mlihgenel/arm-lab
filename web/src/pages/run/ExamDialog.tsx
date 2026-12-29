import { useState } from "react";
import { matches, modelName, type Model } from "../../state/models";
import { useStatus } from "../../state/panel";
import { startExam } from "../../state/rounds";
import { sceneTitle, useScenes } from "../../state/scenes";
import { text } from "../../text/en";
import { Button, Dialog, Field, NumberField } from "../../ui";
import record from "../record/Record.module.css";
import css from "./Round.module.css";

const words = text.exam;
const MOST = 2;
const FALLBACK_SCENES = [
  { name: "cube", title: text.sim.scenes.cube ?? "Cube" },
  { name: "pencil", title: text.sim.scenes.pencil ?? "Pencil" },
];

export function ExamDialog({
  rows,
  initialModel,
  onClose,
}: {
  rows: Model[];
  initialModel?: string;
  onClose: () => void;
}) {
  const sceneRows = useScenes(true);
  const usableScenes = sceneRows.length
    ? sceneRows.filter((row) => !row.problem).map((row) => ({ name: row.name, title: sceneTitle(row.name, sceneRows) }))
    : FALLBACK_SCENES;
  const trained = rows.filter((row) => row.id !== "practice");
  const defaultSelected = initialModel
    ? trained.filter((row) => row.id === initialModel && row.downloaded && !row.problem).map((row) => row.id)
    : [];

  const [scene, setScene] = useState(() => usableScenes[0]?.name ?? "cube");
  const [models, setModels] = useState<string[]>(defaultSelected);
  const [find, setFind] = useState("");
  const [places, setPlaces] = useState<number | null>(20);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const connected = useStatus((status) => status.state !== "DISCONNECTED", false);

  const chosenScene = usableScenes.some((item) => item.name === scene) ? scene : (usableScenes[0]?.name ?? "cube");
  const pick = (id: string) => setModels(models.includes(id) ? models.filter((one) => one !== id) : [...models, id]);
  const ready = Boolean(chosenScene) && models.length >= 1 && models.length <= MOST && places !== null;

  async function submit() {
    if (!ready || places === null) return;
    setBusy(true);
    setError("");
    const problem = await startExam({ models, scene: chosenScene, places });
    setBusy(false);
    if (problem) setError(problem);
    else onClose();
  }

  return (
    <Dialog
      title={words.title}
      onClose={onClose}
      actions={
        <>
          <Button onClick={onClose}>{words.cancel}</Button>
          <Button variant="primary" busy={busy} disabled={!ready} onClick={() => void submit()}>
            {words.start}
          </Button>
        </>
      }
    >
      <div className={css.form}>
        <Field label={words.scene}>
          <select value={chosenScene} onChange={({ target }) => setScene(target.value)}>
            {usableScenes.map((item) => (
              <option key={item.name} value={item.name}>
                {item.title}
              </option>
            ))}
          </select>
        </Field>
        <fieldset className={record.plain}>
          <legend className={css.legend}>{words.models}</legend>
          {trained.length > 3 && (
            <Field label={text.run.find}>
              <input type="search" value={find} onChange={({ target }) => setFind(target.value)} />
            </Field>
          )}
          <div className={css.models}>
            {trained.length === 0 ? (
              <p className={record.fact}>{words.noModels}</p>
            ) : (
              trained
                .filter((row) => matches(row, find) || models.includes(row.id))
                .map((row) => {
                  const why = row.problem ?? (row.downloaded ? "" : words.far);
                  const disabled = Boolean(why) || (models.length >= MOST && !models.includes(row.id));
                  return (
                    <label key={row.id} className={record.check}>
                      <input
                        type="checkbox"
                        checked={models.includes(row.id)}
                        disabled={disabled}
                        onChange={() => pick(row.id)}
                      />
                      <span>
                        {modelName(row)}
                        {why && <small>{why}</small>}
                      </span>
                    </label>
                  );
                })
            )}
          </div>
        </fieldset>
        <NumberField label={words.places} value={places} min={1} max={50} whole onChange={setPlaces} />
        <p className={record.fact}>
          {words.note} {connected && <b>{words.waits}</b>}{" "}
          {models.length > 0 && places !== null && words.total(places * models.length)}{" "}
          {(places ?? 20) < 20 && words.few}
        </p>
        {error && (
          <p role="alert" className={record.refused}>
            {error}
          </p>
        )}
      </div>
    </Dialog>
  );
}
