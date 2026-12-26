import { Trash2 } from "lucide-react";
import { useState } from "react";
import { text } from "../../text/en";
import { Button, Field, NumberField, Panel, Segmented } from "../../ui";
import { CONTAINERS, LARGEST, MATERIALS, OBJECTS, SMALLEST, TABLE, type ContainerPart, type Material, type SceneFile, type Size, type ThingPart, type View } from "./catalog";
import { areaSize, change, farAway, find, isArea, mid, nameProblem, remove, rename, scaled, typed, unfinished, where, withArea, withFixed, withTable, withTask } from "./draft";
import css from "./Editor.module.css";
import { LightPanel } from "./LightPanel";
import { sizeOf } from "./solids";
import { edits } from "./useDraft";

const words = text.editor;
const cm = (metres: number) => Math.round(metres * 1e4) / 100;
const metres = (centimetres: number) => Math.round(centimetres * 100) / 1e4;
const options = (labels: Record<string, string>) => Object.entries(labels).map(([value, label]) => ({ value, label }));

interface LengthProps { label: string; value: number; from: number; to: number; tag: string; set: (scene: SceneFile, metres: number) => SceneFile }
/** A length in centimetres. What is out of range is not taken over. */
const Length = ({ label, value, from, to, tag, set }: LengthProps) => (
  <NumberField label={label} unit="cm" step={0.1} value={cm(value)} min={cm(from)} max={cm(to)}
    onChange={(next) => { if (next !== null && next !== cm(value)) edits.change((scene) => set(scene, metres(next)), tag); }} />
);

function Name({ scene, id }: { scene: SceneFile; id: string }) {
  const [name, setName] = useState(id);
  const problem = nameProblem(scene, id, name);
  const take = () => {
    if (problem) { setName(id); return; }
    if (name === id) return;
    edits.change((now) => rename(now, id, name));
    edits.select(name);
  };
  return (
    <Field label={words.name} error={problem ? words.names[problem] : undefined}>
      <input type="text" value={name} maxLength={41} spellCheck={false} onChange={({ target }) => setName(target.value)} onBlur={take}
        onKeyDown={(event) => { if (event.key === "Enter") take(); }} /></Field>
  );
}

function Place({ scene, id }: { scene: SceneFile; id: string }) {
  const [x, y] = where(scene, id)!;
  const [middle, , ] = TABLE.middle as Size;
  const [depth, width] = scene.table.size;
  return <div className={css.pair}>
    <Length label={words.forward} value={x} from={Math.max(-1, middle - depth / 2)} to={Math.min(1, middle + depth / 2)} tag={`${id}.x`} set={(now, to) => typed(now, id, to, where(now, id)![1])} />
    <Length label={words.left} value={y} from={-width / 2} to={width / 2} tag={`${id}.y`} set={(now, to) => typed(now, id, where(now, id)![0], to)} />
  </div>;
}
const Colour = ({ id, color }: { id: string; color: string }) => (
  <Field label={words.color}><input type="color" value={color} onChange={({ target }) => edits.change((scene) => change(scene, id, { color: target.value }), `${id}.color`)} onBlur={edits.settle} /></Field>
);
const Turn = ({ id, turn, set }: { id: string; turn: number; set: (scene: SceneFile, to: number) => SceneFile }) => (
  <NumberField label={words.turn} unit="°" step={0.1} value={turn} min={-180} max={180} onChange={(to) => { if (to !== null) edits.change((scene) => set(scene, to), `${id}.turn`); }} />
);

function SizeFields({ part }: { part: ThingPart }) {
  const { id, shape } = part;
  const size = sizeOf(part);
  if (shape === "custom") {
    return <>
      <p className={css.note}>{words.madeOf(part.parts!.length)}</p>
      <Length label={words.longest} value={Math.max(...size)} from={SMALLEST} to={LARGEST} tag={`${id}.size`} set={(now, to) => scaled(now, id, to)} />
    </>;
  }
  const { smallest, largest, round, fixed } = OBJECTS[shape];
  const side = (label: string, axes: number[]) => (
    <Length key={label} label={label} value={size[axes[0]!]!} from={smallest} to={largest} tag={`${id}.size.${axes.join()}`}
      set={(now, to) => change(now, id, { size: sizeOf(find(now, id) as ThingPart).map((old, axis) => (axes.includes(axis) ? to : old)) as Size })} />);
  if (fixed) return <p className={css.note}>{words.fixedSize}</p>;
  return <div className={css.pair}>
    {round === 3 ? side(words.across, [0, 1, 2]) : round === 2 ? [side(words.across, [0, 1]), side(words.height, [2])] : [side(words.length, [0]), side(words.width, [1]), side(words.height, [2])]}</div>;
}

function ThingFields({ scene, part }: { scene: SceneFile; part: ThingPart }) {
  const { id, mass, start, fixed } = part;
  const moved = scene.task.put === id;
  const turn = (to: ThingPart["start"]["turn"]) => (now: SceneFile) => change(now, id, { start: { ...(find(now, id) as ThingPart).start, turn: to } });
  const area = isArea(part);
  const span = (value: ThingPart["start"]["x"]) => (typeof value === "number" ? 0 : value[1] - value[0]);
  return <>
    <SizeFields part={part} />
    <div className={css.pair}>
      {!fixed && <NumberField label={words.weight} unit="g" step={0.1} value={Math.round(mass * 1e5) / 100} min={1} max={1000} onChange={(to) => { if (to !== null) edits.change((now) => change(now, id, { mass: to / 1000 }), `${id}.mass`); }} />}
      <Colour id={id} color={part.color} />
    </div>
    {!fixed && <p className={css.note}>{words.weightNote}</p>}
    <label className={css.check} title={moved ? words.fixedTask : undefined}><input type="checkbox" checked={fixed === true} disabled={moved} onChange={({ target }) => edits.change((now) => withFixed(now, id, target.checked))} />{words.fixed}</label>
    {fixed && <p className={css.note}>{words.fixedNote}</p>}
    <h3 className={css.heading}>{fixed ? words.place : words.starts}</h3>
    {!fixed && <Segmented label={words.starts} value={area ? "area" : "place"} options={options({ place: words.place, area: words.area })} onChange={(to) => edits.change((now) => withArea(now, id, to === "area"))} />}
    <Place scene={scene} id={id} />
    {area && <div className={css.pair}>
      <Length label={words.deep} value={span(start.x)} from={0} to={scene.table.size[0]} tag={`${id}.deep`} set={(now, to) => areaSize(now, id, to, span((find(now, id) as ThingPart).start.y))} />
      <Length label={words.wide} value={span(start.y)} from={0} to={scene.table.size[1]} tag={`${id}.wide`} set={(now, to) => areaSize(now, id, span((find(now, id) as ThingPart).start.x), to)} />
    </div>}
    {area && <p className={css.note}>{words.areaNote}</p>}
    {!fixed && <><h3 className={css.heading}>{words.turns}</h3>
    <Segmented label={words.turns} value={typeof start.turn === "number" ? "set" : "any"} options={options({ set: words.set, any: words.any })}
      onChange={(to) => edits.change(turn(to === "any" ? [-180, 180] : mid(start.turn)))} /></>}
    {typeof start.turn === "number" && <Turn id={id} turn={start.turn} set={(now, to) => turn(to)(now)} />}
  </>;
}

function ContainerFields({ scene, part }: { scene: SceneFile; part: ContainerPart }) {
  const { id, shape, inner, height } = part;
  const { lowest, highest, round } = CONTAINERS[shape];
  const side = (label: string, axes: number[]) => (
    <Length label={label} value={inner[axes[0]!]!} from={0.02} to={0.4} tag={`${id}.inner.${axes.join()}`}
      set={(now, to) => change(now, id, { inner: (find(now, id) as ContainerPart).inner.map((old, axis) => (axes.includes(axis) ? to : old)) as [number, number] })} />);
  return <>
    <h3 className={css.heading}>{words.inside}</h3>
    <div className={css.pair}>
      {round ? side(words.across, [0, 1]) : <>{side(words.length, [0])}{side(words.width, [1])}</>}
      <Length label={words.height} value={height} from={lowest} to={highest} tag={`${id}.height`} set={(now, to) => change(now, id, { height: to })} />
      <Colour id={id} color={part.color} />
    </div>
    <h3 className={css.heading}>{words.place}</h3>
    <Place scene={scene} id={id} />
    <Turn id={id} turn={part.turn} set={(now, to) => change(now, id, { turn: to })} />
  </>;
}

export function PartPanel({ scene, id }: { scene: SceneFile; id: string }) {
  const part = find(scene, id)!;
  const { put, in: into } = scene.task;
  const target = "inner" in part;
  const inTask = id === put || id === into;
  return (
    <Panel title={words.shapes[part.shape]!} tone="glass" actions={
      <Button size="s" variant="quiet" icon={Trash2} aria-label={words.remove} title={words.remove} tucked why={remove(scene, id) ? undefined : words.keepOne}
        onClick={() => edits.change((now) => remove(now, id) ?? now)} />}>
      {farAway(scene, id) && <p className={css.warn}>{words.farNote}</p>}
      <Name key={id} scene={scene} id={id} />
      {!inTask && !("fixed" in part && part.fixed) && <Button size="s" onClick={() => edits.change((now) => withTask(now, target ? put : id, target ? id : into))}>{target ? words.isTarget : words.isMoved}</Button>}
      {target ? <ContainerFields scene={scene} part={part} /> : <ThingFields scene={scene} part={part} />}
    </Panel>
  );
}

const Ids = ({ label, value, parts, set }: { label: string; value: string; parts: { id: string }[]; set: (id: string) => void }) => (
  <Field label={label}><select value={value} onChange={({ target }) => set(target.value)}>{parts.map(({ id }) => <option key={id}>{id}</option>)}</select></Field>
);

/** The scene as a whole, while nothing is selected. */
export function ScenePanel({ scene }: { scene: SceneFile }) {
  const { title, task, table, objects, containers, cameras } = scene;
  const missing = unfinished(scene);
  const second = cameras.scene.from ?? "own";
  return <>
    <Panel title={words.task} tone="glass">
      <Field label={words.title} error={missing === "title" ? words.noTitle : undefined}>
        <input type="text" value={title} maxLength={80} onChange={({ target }) => edits.change((now) => ({ ...now, title: target.value }), "title")} onBlur={edits.settle} /></Field>
      <div className={css.pair}>
        <Ids label={words.put} value={task.put} parts={objects.filter(({ fixed }) => !fixed)} set={(id) => edits.change((now) => withTask(now, id, now.task.in))} />
        <Ids label={words.into} value={task.in} parts={containers} set={(id) => edits.change((now) => withTask(now, now.task.put, id))} />
      </div>
      <Field label={words.sentence} error={!task.text.trim() ? words.noTask : undefined}>
        <input type="text" value={task.text} maxLength={200} onChange={({ target }) => edits.change((now) => ({ ...now, task: { ...now.task, text: target.value } }), "sentence")} onBlur={edits.settle} /></Field>
    </Panel>
    <Panel title={words.table} tone="glass">
      <Field label={words.material}><select value={table.material} onChange={({ target }) => edits.change((now) => withTable(now, { material: target.value as Material }))}>
        {Object.keys(MATERIALS).map((name) => <option key={name} value={name}>{words.materials[name]}</option>)}</select></Field>
      <div className={css.pair}>
        <label className={css.check}><input type="checkbox" checked={table.color !== undefined} onChange={({ target }) => edits.change((now) => withTable(now, { color: target.checked ? MATERIALS[now.table.material] : undefined }))} />{words.tableColor}</label>
        {table.color && <Field label={words.tableColorOf}><input type="color" value={table.color} onChange={({ target }) => edits.change((now) => withTable(now, { color: target.value }), "table.color")} onBlur={edits.settle} /></Field>}
      </div>
      <div className={css.pair}>
        <Length label={words.deepTable} value={table.size[0]} from={0.4} to={2} tag="table.0" set={(now, to) => withTable(now, { size: [to, now.table.size[1]] })} />
        <Length label={words.wideTable} value={table.size[1]} from={0.4} to={2} tag="table.1" set={(now, to) => withTable(now, { size: [now.table.size[0], to] })} />
      </div>
      <Field label={words.camera}><select value={second} onChange={({ target }) => { if (target.value !== "own") edits.change((now) => ({ ...now, cameras: { scene: { from: target.value as View } } })); }}>
        {Object.entries({ ...words.views, ...(second === "own" ? { own: words.ownView } : {}) }).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></Field>
    </Panel>
    <LightPanel scene={scene} />
  </>;
}
