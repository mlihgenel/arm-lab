import { Blocks, Box, Circle, Cone, Coffee, Cylinder, Inbox, PenLine, Plus, RectangleHorizontal, Star, Target, Triangle, TriangleAlert, TriangleRight, type LucideIcon } from "lucide-react";
import { useState } from "react";
import { text } from "../../text/en";
import { Button, Panel } from "../../ui";
import { SHAPES, type SceneFile } from "./catalog";
import { add, farAway } from "./draft";
import css from "./Editor.module.css";
import { edits, useDraft } from "./useDraft";

const words = text.editor;
const ICONS: Record<string, LucideIcon> = { box: Box, cylinder: Cylinder, sphere: Circle, pencil: PenLine, cone: Cone, wedge: TriangleRight, triangle: Triangle, custom: Blocks, bin: Inbox, tray: RectangleHorizontal, cup: Coffee };

export function ObjectList({ scene }: { scene: SceneFile }) {
  const selected = useDraft((draft) => draft.selected);
  const lamp = useDraft((draft) => draft.lamp);
  const [adding, setAdding] = useState(false);
  const put = (shape: (typeof SHAPES)[number]) => {
    const made = add(scene, shape);
    if (!made) return;
    edits.change(() => made.scene);
    edits.select(made.id);
    setAdding(false);
  };
  return (
    <Panel title={words.objects} tone="glass" collapsible>
      <div className={css.list}>
        <button type="button" aria-pressed={selected === null && lamp === null} className={css.row} onClick={() => edits.select(null)}>{words.scene}</button>
        {[...scene.objects, ...scene.containers].map(({ id, shape }) => {
          const Icon = ICONS[shape]!;
          const role = scene.task.put === id ? words.moved : scene.task.in === id ? words.target : null;
          const Role = scene.task.put === id ? Star : Target;
          const far = farAway(scene, id);
          return (
            <button key={id} type="button" aria-pressed={selected === id} className={css.row} onClick={() => edits.select(id)}
              aria-label={[id, role, far && words.far].filter(Boolean).join(", ")}>
              <Icon size={16} strokeWidth={1.8} aria-hidden /><span>{id}</span>
              {far && <TriangleAlert size={16} strokeWidth={1.8} aria-hidden className={css.far} />}
              {role && <Role size={16} strokeWidth={1.8} aria-hidden className={css.role} />}
            </button>);
        })}
      </div>
      <Button size="s" icon={Plus} aria-expanded={adding} onClick={() => setAdding(!adding)}>{words.add}</Button>
      {adding && <div role="group" aria-label={words.adding} className={css.library}>
        {SHAPES.map((shape) => { const Icon = ICONS[shape]!; return (
          <button key={shape} type="button" className={css.shape} disabled={add(scene, shape) === null} title={add(scene, shape) === null ? words.full : undefined} onClick={() => put(shape)}>
            <Icon size={18} strokeWidth={1.8} aria-hidden />{words.shapes[shape]}</button>); })}
      </div>}
    </Panel>
  );
}
