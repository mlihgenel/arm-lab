import { Lamp as LampIcon, Plus, Trash2 } from "lucide-react";
import { text } from "../../text/en";
import { Button, Field, Panel, Slider } from "../../ui";
import { LOOKS, type SceneFile } from "./catalog";
import css from "./Editor.module.css";
import { aimAt, ASIDE, changeLamp, hang, HIGHEST, lampsOf, LOWEST, MOST_LAMPS, ownLight, shown, withAround, withBackground, withLamp, withLevel, withLook, type Lamp } from "./light";
import { Length } from "./Length";
import { edits, useDraft } from "./useDraft";

const words = text.editor.light;
const OWN = "own";
const percent = (level: number) => Math.round(level * 100);

const Percent = ({ label, value, from = 0, tag, set }: { label: string; value: number; from?: number; tag: string; set: (scene: SceneFile, level: number) => SceneFile }) => (
  <Slider label={label} unit=" %" value={percent(value)} min={from} max={200} step={5} onChange={(to) => edits.change((scene) => set(scene, to / 100), tag)} onDone={edits.settle} />
);

/** Every lamp with its switch, beside the things on the table. */
export function LightList({ scene }: { scene: SceneFile }) {
  const chosen = useDraft((draft) => draft.lamp);
  const lamps = lampsOf(scene);
  const add = () => { edits.change((now) => withLamp(now) ?? now); edits.selectLamp(lamps.length); };
  return (
    <Panel title={words.lamps} tone="glass" collapsible>
      <div className={css.list}>
        {lamps.map(({ enabled }, n) => (
          <div key={n} className={css.lamp} data-off={!enabled}>
            <button type="button" aria-pressed={chosen === n} className={css.row} onClick={() => edits.selectLamp(n)}><LampIcon size={16} strokeWidth={1.8} aria-hidden /><span>{words.lamp(n + 1)}</span></button>
            <input type="checkbox" role="switch" className={css.switch} aria-label={words.isOn(n + 1)} checked={enabled} onChange={({ target }) => edits.change((now) => changeLamp(now, n, { enabled: target.checked }))} />
          </div>))}
        {!lamps.length && <p className={css.note}>{words.none}</p>}
      </div>
      <Button size="s" icon={Plus} tucked why={lamps.length >= MOST_LAMPS ? words.full : undefined} onClick={add}>{words.add}</Button>
    </Panel>
  );
}

/** One lamp. Its place can be pulled in the view, and typed here. */
export function LampPanel({ scene, index, remove }: { scene: SceneFile; index: number; remove: () => void }) {
  const lamp = lampsOf(scene)[index]!;
  const { from: [x, y, z], to } = lamp;
  const tag = (name: string) => `lamp.${index}.${name}`;
  const change = (next: Partial<Lamp>, name?: string) => edits.change((now) => changeLamp(now, index, next), name && tag(name));
  const move = (axis: number, value: number) => (now: SceneFile) => { const at = [...lampsOf(now)[index]!.from] as Lamp["from"]; at[axis] = value; return hang(now, index, ...at); };
  const aim = (axis: number, value: number) => (now: SceneFile) => { const at = [...lampsOf(now)[index]!.to]; at[axis] = value; return aimAt(now, index, at[0]!, at[1]!); };
  return (
    <Panel title={words.lamp(index + 1)} tone="glass" actions={<Button size="s" variant="quiet" icon={Trash2} aria-label={words.remove} title={words.remove} onClick={remove} />}>
      <label className={css.check}><input type="checkbox" checked={lamp.enabled} onChange={({ target }) => change({ enabled: target.checked })} />{words.on}</label>
      <Percent label={words.level} value={lamp.level} tag={tag("level")} set={(now, level) => changeLamp(now, index, { level })} />
      <Slider label={words.width} unit="°" value={Math.round(lamp.width)} min={5} max={120} step={5} onChange={(width) => change({ width }, "width")} onDone={edits.settle} />
      <div className={css.pair}>
        <Field label={words.color}><input type="color" value={lamp.color} onChange={({ target }) => change({ color: target.value }, "color")} onBlur={edits.settle} /></Field>
        <label className={css.check}><input type="checkbox" checked={lamp.shadow} onChange={({ target }) => change({ shadow: target.checked })} />{words.shadow}</label>
      </div>
      <h3 className={css.heading}>{words.hangs}</h3>
      <div className={css.pair} role="group" aria-label={words.hangs}>
        <Length label={text.editor.forward} value={x} from={-ASIDE} to={ASIDE} tag={tag("x")} set={(now, to) => move(0, to)(now)} />
        <Length label={text.editor.left} value={y} from={-ASIDE} to={ASIDE} tag={tag("y")} set={(now, to) => move(1, to)(now)} />
        <Length label={words.above} value={z} from={LOWEST} to={HIGHEST} tag={tag("z")} set={(now, to) => move(2, to)(now)} />
      </div>
      <h3 className={css.heading}>{words.shines}</h3>
      <div className={css.pair} role="group" aria-label={words.shines}>
        <Length label={text.editor.forward} value={to[0]} from={-1} to={1} tag={tag("to.x")} set={(now, value) => aim(0, value)(now)} />
        <Length label={text.editor.left} value={to[1]} from={-1} to={1} tag={tag("to.y")} set={(now, value) => aim(1, value)(now)} />
      </div>
    </Panel>
  );
}

/** The light as a whole. */
export function LightPanel({ scene }: { scene: SceneFile }) {
  const { look, light } = scene;
  const own = light?.sources !== undefined;
  const { background } = shown(look, light);
  return (
    <Panel title={text.editor.look} tone="glass">
      <Field label={text.editor.look}><select value={own ? OWN : look} onChange={({ target }) => edits.change((now) => (target.value === OWN ? ownLight(now) : withLook(now, target.value)))}>
        {LOOKS.map((value) => <option key={value} value={value}>{text.editor.looks[value]}</option>)}
        <option value={OWN}>{words.own}</option></select></Field>
      <Percent label={words.all} value={light?.level ?? 1} from={10} tag="light.level" set={withLevel} />
      {own && <>
        <Percent label={words.around} value={light.around ?? 1} tag="light.around" set={withAround} />
        <div className={css.pair}>
          {([0, 1] as const).map((half) => <Field key={half} label={words.background[half]!}><input type="color" value={background[half]} onChange={({ target }) => edits.change((now) => withBackground(now, half, target.value), `light.background.${half}`)} onBlur={edits.settle} /></Field>)}
        </div>
      </>}
      <p className={css.note}>{text.editor.looksNote}</p>
    </Panel>
  );
}
