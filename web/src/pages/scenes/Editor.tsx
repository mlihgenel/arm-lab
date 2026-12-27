import { ArrowLeft, Play, Redo2, Save, ShieldCheck, Undo2 } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { go } from "../../routes";
import { StageLayout } from "../../shell/StageLayout";
import { SceneView, types } from "../../stage/SceneView";
import { chooseScene } from "../../state/arm";
import { every } from "../../state/every";
import { usePanel } from "../../state/panel";
import { checkScene, useSceneList, type Report } from "../../state/scenes";
import { text } from "../../text/en";
import { Button, Dialog, EmptyState, Panel, StatusDot } from "../../ui";
import { ARM, FARTHEST, NEAREST, type SceneFile } from "./catalog";
import { CheckReport } from "./CheckReport";
import { arranged, drawnAs, idOf } from "./describe";
import { farAway, find, isArea, nudge, place, remove, stretch, turn, unfinished } from "./draft";
import css from "./Editor.module.css";
import { aimAt, hang, lampsOf, pull, withoutLamp } from "./light";
import { LampPanel, LightList } from "./LightPanel";
import { ObjectList } from "./ObjectList";
import { PartPanel, ScenePanel } from "./Properties";
import { edits, useDraft } from "./useDraft";
import { useNoChoice, useNoControl } from "./why";

const words = text.editor;
const LAMP_STEP = 0.01;
/** Which one it is, also when it gets another name. */
const places = ({ objects, containers }: SceneFile) => [...objects, ...containers].map(({ id }) => id);
/** They are in the way of nobody who did not touch the light. */
const lampsShown = (scene: SceneFile, lamp: number | null) => (scene.light?.sources || lamp !== null ? lampsOf(scene) : []);
const removeLamp = (index: number) => { edits.change((scene) => withoutLamp(scene, index)); edits.selectLamp(null); };
const both = (span: number | [number, number]): [number, number] => (typeof span === "number" ? [span, span] : span);
const hands = {
  pick: (id: string | null) => edits.select(id && idOf(id)),
  drag: (id: string, x: number, y: number) => edits.change((scene) => place(scene, idOf(id), x, y), "drag"),
  stretch: (corner: [number, number], x: number, y: number) => {
    const { selected } = useDraft.getState();
    if (selected) edits.change((scene) => stretch(scene, selected, corner, x, y), "stretch");
  },
  drop: edits.settle,
  lamp: edits.selectLamp,
  hang: (index: number, x: number, y: number, z: number) => edits.change((scene) => pull(scene, index, x, y, z), "hang"),
  aim: (index: number, x: number, y: number) => edits.change((scene) => aimAt(scene, index, x, y), "aim"),
};

function Drawing({ scene, selected, lamp }: { scene: SceneFile; selected: string | null; lamp: number | null }) {
  const draft = useMemo(() => {
    const part = find(scene, selected);
    const area = part && "start" in part && isArea(part) ? { x: both(part.start.x), y: both(part.start.y) } : null;
    return { ...arranged(scene), area, selected: selected && drawnAs(selected), far: selected !== null && farAway(scene, selected), reach: { x: ARM.x, near: NEAREST, far: FARTHEST }, lamps: lampsShown(scene, lamp), lamp };
  }, [scene, selected, lamp]);
  const push = (x: number, y: number) => {
    if (selected) edits.change((now) => nudge(now, selected, x, y), "push");
    else if (lamp !== null) edits.change((now) => { const [a, b, z] = lampsOf(now)[lamp]!.from; return hang(now, lamp, a + x * LAMP_STEP, b + y * LAMP_STEP, z); }, "push");
  };
  return <SceneView draft={draft} hands={hands} push={push} label={words.keys} hint={lamp === null ? words.hint : words.light.hint} />;
}

/** Undo everywhere but in a text; the rest for what is selected. Space is the emergency stop. */
function useKeys() {
  useEffect(() => {
    const press = (event: KeyboardEvent) => {
      if (types(event.target) || event.altKey) return;
      const { selected, lamp } = useDraft.getState();
      const key = event.key.toLowerCase();
      if (event.metaKey || event.ctrlKey) {
        if (key === "z") (event.shiftKey ? edits.redo : edits.undo)();
        else if (key === "y" && event.ctrlKey) edits.redo();
        else return;
      } else if (key === "escape") edits.select(null);
      else if (selected && key === "r") edits.change((scene) => turn(scene, selected, event.shiftKey ? -15 : 15));
      else if (selected && (key === "delete" || key === "backspace")) edits.change((scene) => remove(scene, selected) ?? scene);
      else if (lamp !== null && (key === "delete" || key === "backspace")) removeLamp(lamp);
      else return;
      event.preventDefault();
    };
    window.addEventListener("keydown", press);
    return () => window.removeEventListener("keydown", press);
  }, []);
}

function Conflict() {
  const [later, setLater] = useState(false);
  const noControl = useNoControl();
  const { saving, by } = useDraft();
  const title = by ? words.changedBy(by) : words.conflict;
  if (later) return <Panel title={title} tone="glass"><Button size="s" onClick={() => setLater(false)}>{words.keep}…</Button></Panel>;
  const copy = async () => { const name = await edits.saveCopy(); if (name) go(`scenes/edit/${name}`); };
  return (
    <Dialog title={title} onClose={() => setLater(true)} actions={<>
      <Button disabled={saving} onClick={() => void edits.takeStored()}>{words.take}</Button>
      <Button variant="primary" tucked why={noControl ?? undefined} busy={saving} onClick={() => void copy()}>{words.keep}</Button></>}>
      <p>{words.conflictText}</p>
    </Dialog>
  );
}

function Actions({ scene, check }: { scene: SceneFile; check: () => void }) {
  const { name, dirty, saving } = useDraft();
  const { checking } = useSceneList();
  const noControl = useNoControl();
  const noChoice = useNoChoice();
  const missing = unfinished(scene);
  const wrong = noControl ?? (missing === "title" ? words.noTitle : missing ? words.noTask : undefined);
  const attempt = async () => { if (await edits.save() && await chooseScene(name)) go("operate"); };
  const cannot = wrong ?? noChoice ?? undefined;
  return <>
    <div className={css.state}><StatusDot tone={dirty ? "warn" : "ok"} label={dirty ? words.unsaved : words.saved} />{cannot && <span>{cannot}</span>}</div>
    <Button icon={ShieldCheck} tucked why={wrong} disabled={checking !== null} busy={checking === name} onClick={check}>{checking === name ? words.checking : words.check}</Button>
    <Button icon={Play} tucked why={cannot} disabled={saving} onClick={() => void attempt()}>{words.tryIt}</Button>
    <Button variant="primary" icon={Save} tucked why={wrong} disabled={!dirty} busy={saving} onClick={() => void edits.save()}>{words.save}</Button>
  </>;
}

/** The user puts a scene together. `name` is the name of its file. */
export default function Editor({ name }: { name: string }) {
  const { scene, selected, lamp, failed, past, future, restored, conflict, news, by } = useDraft();
  const link = usePanel((panel) => panel.link);
  const [checked, setChecked] = useState<{ report: Report; scene: SceneFile } | null>(null);
  useEffect(() => { void edits.open(name); return edits.close; }, [name]);
  useEffect(() => (link === "open" ? every(2000, edits.follow) : undefined), [link, name]);
  useKeys();
  const back = <Button size="s" icon={ArrowLeft} onClick={() => go("scenes")}>{words.back}</Button>;
  if (failed) return <div className={css.failed}><EmptyState title={text.scenes.failed} text={failed} action={back} /></div>;
  if (!scene) return <p className={css.failed}>{words.loading}</p>;
  const check = async () => { const report = await checkScene(name, scene); if (report && useDraft.getState().name === name) setChecked({ report, scene }); };
  return (
    <StageLayout
      aside={<>
        <div className={css.top}>{back}
          <Button size="s" icon={Undo2} aria-label={words.undo} title={words.undo} disabled={!past.length} onClick={edits.undo} />
          <Button size="s" icon={Redo2} aria-label={words.redo} title={words.redo} disabled={!future.length} onClick={edits.redo} /></div>
        {news && <Panel title={by ? words.changedBy(by) : words.conflict} tone="glass"><p role="status" className={css.note}>{words.news}</p></Panel>}
        <ObjectList scene={scene} />
        <LightList scene={scene} />
        {restored && !conflict && <Panel title={words.unsaved} tone="glass"><p className={css.note}>{words.restored}</p><Button size="s" onClick={edits.discard}>{words.discard}</Button></Panel>}
      </>}
      panel={<>
        {checked && <CheckReport report={checked.report} older={checked.scene !== scene} scene={scene} />}
        {selected ? <PartPanel key={places(scene).indexOf(selected)} scene={scene} id={selected} /> : lamp !== null ? <LampPanel key={`lamp-${lamp}`} scene={scene} index={lamp} remove={() => removeLamp(lamp)} /> : <ScenePanel scene={scene} />}
      </>}
      dock={<Actions scene={scene} check={() => void check()} />}>
      <Drawing scene={scene} selected={selected} lamp={lamp} />
      {conflict && <Conflict />}
    </StageLayout>
  );
}
