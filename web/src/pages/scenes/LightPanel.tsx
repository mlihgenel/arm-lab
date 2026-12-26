import { Lamp as LampIcon, Sun, Trash2 } from "lucide-react";
import { useState } from "react";
import { text } from "../../text/en";
import { Button, Field, Panel, Segmented, Slider } from "../../ui";
import { LOOKS, type SceneFile } from "./catalog";
import css from "./Editor.module.css";
import { aim, aimed, changeLamp, MOST_LIGHTS, ownLight, shown, withAround, withLamp, withLevel, withLook, withoutLamp, withSky, type Aim, type Kind, type Lamp } from "./light";
import { edits } from "./useDraft";

const words = text.editor.light;
const OWN = "own";
/** Seen from the arm. */
const side = (direction: number) => words.from[Math.abs(direction) <= 45 ? "ahead" : Math.abs(direction) >= 135 ? "behind" : direction > 0 ? "left" : "right"];
const percent = (level: number) => Math.round(level * 100);

const Percent = ({ label, value, from = 0, tag, set }: { label: string; value: number; from?: number; tag: string; set: (scene: SceneFile, level: number) => SceneFile }) => (
  <Slider label={label} unit=" %" value={percent(value)} min={from} max={200} step={5} onChange={(to) => edits.change((scene) => set(scene, to / 100), tag)} onDone={edits.settle} />
);

/** One light. What the sliders say is worked out from the place in the file, and goes back into it. */
function LampFields({ lamp, index }: { lamp: Lamp; index: number }) {
  const tag = (name: string) => `light.${index}.${name}`;
  const change = (to: Partial<Lamp>, name?: string) => edits.change((scene) => changeLamp(scene, index, to), name && tag(name));
  const at = aim(lamp);
  const move = (to: Partial<Aim>, name: string) => change(aimed(lamp, { ...at, ...to }), name);
  return <>
    <Segmented label={words.kind} value={lamp.kind} options={(["daylight", "lamp"] as const).map((value: Kind) => ({ value, label: words.kinds[value], icon: value === "lamp" ? LampIcon : Sun }))} onChange={(kind) => change({ kind })} />
    <Slider label={words.direction} says={`${side(at.direction)}, ${Math.round(at.direction)}°`} value={Math.round(at.direction)} min={-180} max={180} step={5} onChange={(direction) => move({ direction }, "direction")} onDone={edits.settle} />
    <Slider label={words.height} unit="°" value={Math.round(at.height)} min={5} max={90} step={5} onChange={(height) => move({ height }, "height")} onDone={edits.settle} />
    {lamp.kind === "lamp" && <>
      <Slider label={words.far} unit=" cm" value={Math.round(at.far * 100)} min={10} max={200} step={5} onChange={(far) => move({ far: far / 100 }, "far")} onDone={edits.settle} />
      <Slider label={words.width} unit="°" value={Math.round(lamp.width!)} min={5} max={120} step={5} onChange={(width) => change({ width }, "width")} onDone={edits.settle} />
    </>}
    <Slider label={words.level} unit=" %" value={percent(lamp.level)} min={0} max={200} step={5} onChange={(level) => change({ level: level / 100 }, "level")} onDone={edits.settle} />
    <div className={css.pair}>
      <Field label={words.color}><input type="color" value={lamp.color} onChange={({ target }) => change({ color: target.value }, "color")} onBlur={edits.settle} /></Field>
      <label className={css.check}><input type="checkbox" checked={lamp.shadow} onChange={({ target }) => change({ shadow: target.checked })} />{words.shadow}</label>
    </div>
  </>;
}

export function LightPanel({ scene }: { scene: SceneFile }) {
  const { look, light } = scene;
  const [chosen, choose] = useState(0);
  const sources = light?.sources;
  const index = Math.min(chosen, (sources?.length ?? 0) - 1);
  const lamp = sources?.[index];
  const full = (sources?.length ?? 0) >= MOST_LIGHTS ? words.full : undefined;
  const add = (kind: Kind) => { edits.change((now) => withLamp(now, kind) ?? now); choose(sources!.length); };
  const { sky } = shown(look, light);
  const options = [...LOOKS.map((value) => ({ value, label: text.editor.looks[value]! })), { value: OWN, label: words.own }];
  return (
    <Panel title={text.editor.look} tone="glass">
      <Field label={text.editor.look}><select value={sources ? OWN : look} onChange={({ target }) => edits.change((now) => (target.value === OWN ? ownLight(now) : withLook(now, target.value)))}>
        {options.map(({ value, label }) => <option key={value} value={value}>{label}</option>)}</select></Field>
      <Percent label={words.all} value={light?.level ?? 1} from={10} tag="light.level" set={withLevel} />
      {sources && <>
        <Percent label={words.around} value={light.around ?? 1} tag="light.around" set={withAround} />
        <div className={css.pair}>
          {([0, 1] as const).map((half) => <Field key={half} label={words.sky[half]!}><input type="color" value={sky[half]} onChange={({ target }) => edits.change((now) => withSky(now, half, target.value), `light.sky.${half}`)} onBlur={edits.settle} /></Field>)}
        </div>
        <h3 className={css.heading}>{words.lights}</h3>
        {lamp && <div className={css.pick}>
          <Segmented label={words.lights} value={String(index)} options={sources.map((_, n) => ({ value: String(n), label: String(n + 1) }))} onChange={(to) => choose(Number(to))} />
          <Button size="s" variant="quiet" icon={Trash2} aria-label={words.remove} title={words.remove} onClick={() => edits.change((now) => withoutLamp(now, index))} /></div>}
        {lamp ? <LampFields key={index} lamp={lamp} index={index} /> : <p className={css.note}>{words.none}</p>}
        <div className={css.lamps}>
          <Button size="s" icon={LampIcon} tucked why={full} onClick={() => add("lamp")}>{words.addLamp}</Button>
          <Button size="s" icon={Sun} tucked why={full} onClick={() => add("daylight")}>{words.addSun}</Button>
        </div>
      </>}
      <p className={css.note}>{text.editor.looksNote}</p>
    </Panel>
  );
}
