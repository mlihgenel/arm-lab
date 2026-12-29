import { useState } from "react";
import { go } from "../../routes";
import { DATASET_NAME_RE } from "../../state/datasetRules";
import { notify, useStatus } from "../../state/panel";
import { useRecording } from "../../state/recording";
import { makeEpisodes, sceneTitle, type Variation } from "../../state/scenes";
import { text } from "../../text/en";
import { Button, Dialog, Field, NumberField, Segmented } from "../../ui";
import css from "./Editor.module.css";
import { useNoControl } from "./why";

const words = text.scenes.make;
const VARIATIONS: Variation[] = ["all", "look", "place"];

function freeName(scene: string, taken: string[]) {
  const wanted = `${scene}-sim`;
  let n = 1;
  while (taken.includes(n === 1 ? wanted : `${wanted}-${n}`)) n++;
  return n === 1 ? wanted : `${wanted}-${n}`;
}

/** A dataset of a scene, made in the background while nobody moves the arm. */
export default function MakeEpisodes({ scene, onClose }: { scene: string; onClose: () => void }) {
  const datasets = useRecording((recording) => recording.datasets);
  const taken = datasets.filter(({ root_kind }) => root_kind === "write").map(({ name }) => name);
  const [typed, setTyped] = useState<string | null>(null);
  const [count, setCount] = useState<number | null>(50);
  const [variation, setVariation] = useState<Variation>("all");
  const [busy, setBusy] = useState(false);
  const [refused, setRefused] = useState("");
  const noControl = useNoControl();
  const connected = useStatus((status) => status.state !== "DISCONNECTED", false);
  const name = (typed ?? freeName(scene, taken)).trim();
  const wrong = !DATASET_NAME_RE.test(name) ? words.letters : taken.includes(name) ? words.taken : undefined;
  const why = noControl ?? wrong ?? (count === null ? text.ui.range(1, 500) : undefined);
  const start = async () => {
    setBusy(true);
    setRefused("");
    try {
      await makeEpisodes({ name, scene, episodes: count!, variation });
    } catch (error) {
      setRefused((error as Error).message);
      setBusy(false);
      return;
    }
    notify({ tone: "ok", text: words.started(name), source: "scenes" });
    onClose();
    go("activity");
  };
  return (
    <Dialog title={words.title(sceneTitle(scene))} onClose={onClose} actions={<>
      <Button onClick={onClose}>{text.scenes.cancel}</Button>
      <Button variant="primary" busy={busy} why={why} tucked onClick={() => void start()}>{words.start}</Button></>}>
      <div className={css.steps}>
        <Field label={words.name} error={wrong}><input type="text" value={typed ?? name} maxLength={64} spellCheck={false} onChange={({ target }) => setTyped(target.value)} /></Field>
        <NumberField label={words.count} value={count} min={1} max={500} whole onChange={setCount} />
        <h3 className={css.heading}>{words.variation}</h3>
        <Segmented label={words.variation} value={variation} options={VARIATIONS.map((value) => ({ value, label: words.variations[value] }))} onChange={setVariation} />
        <p className={css.note}>{words.notes[variation]}</p>
        <p className={css.note}>{words.note}{connected && <> <b>{words.waits}</b></>}</p>
        {refused && <p role="alert" className={css.wrong}>{refused}</p>}
      </div>
    </Dialog>
  );
}
