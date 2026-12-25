import { useState } from "react";
import { go } from "../../routes";
import { text } from "../../text/en";
import { Button, Dialog, Field, Segmented } from "../../ui";
import { CONTAINERS, LOOKS, MATERIALS, OBJECTS, type ContainerShape, type Material, type ObjectShape } from "./catalog";
import { newScene } from "./draft";
import css from "./Editor.module.css";
import { createScene } from "./useDraft";
import { useNoControl } from "./why";

const words = text.editor;

/** Three questions, and there is a scene that works; the editor opens with it. */
export default function NewScene({ onClose }: { onClose: () => void }) {
  const [step, setStep] = useState(0);
  const [look, setLook] = useState(LOOKS[0]!);
  const [material, setMaterial] = useState<Material>("oak");
  const [put, setPut] = useState<ObjectShape>("box");
  const [into, setInto] = useState<ContainerShape>("bin");
  const [title, setTitle] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const noControl = useNoControl();
  const made = newScene(put, into, look, material);
  const named = title ?? made.title;
  const last = step === words.steps.length - 1;
  const next = async () => {
    if (!last) { setStep(step + 1); return; }
    setBusy(true);
    const name = await createScene({ ...made, title: named.trim() });
    setBusy(false);
    if (name) go(`scenes/edit/${name}`);
  };
  const shapes = (all: object) => Object.keys(all).map((shape) => <option key={shape} value={shape}>{words.shapes[shape]}</option>);
  return (
    <Dialog title={words.create} onClose={onClose} actions={<>
      {step > 0 && <Button disabled={busy} onClick={() => setStep(step - 1)}>{words.backStep}</Button>}
      <Button variant="primary" busy={busy} tucked why={!last ? undefined : noControl ?? (named.trim() ? undefined : words.noTitle)} onClick={() => void next()}>{last ? words.make : words.next}</Button></>}>
      <div className={css.steps}>
        <ol className={css.progress}>{words.steps.map((label, n) => <li key={label} aria-current={n === step ? "step" : undefined}>{label}</li>)}</ol>
        {step === 0 && <>
          <Field label={words.material}><select value={material} onChange={({ target }) => setMaterial(target.value as Material)}>{Object.keys(MATERIALS).map((name) => <option key={name} value={name}>{words.materials[name]}</option>)}</select></Field>
          <h3 className={css.heading}>{words.look}</h3>
          <Segmented label={words.look} value={look} options={LOOKS.map((value) => ({ value, label: words.looks[value]! }))} onChange={setLook} /></>}
        {step === 1 && <>
          <Field label={words.what}><select value={put} onChange={({ target }) => setPut(target.value as ObjectShape)}>{shapes(OBJECTS)}</select></Field>
          <Field label={words.where}><select value={into} onChange={({ target }) => setInto(target.value as ContainerShape)}>{shapes(CONTAINERS)}</select></Field></>}
        {last && <Field label={words.title} hint={words.newNote}><input type="text" value={named} maxLength={80} onChange={({ target }) => setTitle(target.value)} /></Field>}
      </div>
    </Dialog>
  );
}
