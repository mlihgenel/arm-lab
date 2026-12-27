import { ArrowRight, Boxes, Clapperboard, Copy, PencilRuler, Plus, ShieldCheck, Trash2 } from "lucide-react";
import { lazy, Suspense, useCallback, useEffect, useRef, useState } from "react";
import { api } from "../../api/http";
import { go } from "../../routes";
import { chooseScene } from "../../state/arm";
import { usePanel, useStatus } from "../../state/panel";
import { loadDatasets, useRecording } from "../../state/recording";
import { checkScene, copyScene, hasDraft, loadScenes, problemText, sceneTitle, trashScene, useSceneList, useScenes, type SceneRow } from "../../state/scenes";
import { ScenePicture } from "../../stage/ScenePicture";
import { text } from "../../text/en";
import { Button, Dialog, EmptyState, StatusDot } from "../../ui";
import type { SceneFile } from "./catalog";
import css from "./Scenes.module.css";
import { useNoChoice, useNoControl } from "./why";

const MakeEpisodes = lazy(() => import("./MakeEpisodes"));
const NewScene = lazy(() => import("./NewScene"));

const words = text.scenes;

function Trash({ row, used, onClose }: { row: SceneRow; used: boolean; onClose: () => void }) {
  const [busy, setBusy] = useState(false);
  const noControl = useNoControl();
  const move = async () => { setBusy(true); await trashScene(row.name); onClose(); };
  return (
    <Dialog title={words.trashTitle(row.title || row.name)} onClose={onClose} actions={<>
      <Button onClick={onClose}>{words.cancel}</Button>
      <Button variant="danger" busy={busy} why={noControl ?? undefined} onClick={() => void move()}>{words.trash}</Button></>}>
      <p>{words.trashText}{used && ` ${words.trashUsed}`}</p>
    </Dialog>
  );
}

async function drawing(name: string) {
  const [{ arranged }, { scene }] = await Promise.all([import("./describe"), api<{ scene: SceneFile }>(`/api/scenes/${encodeURIComponent(name)}`)]);
  return arranged(scene);
}

function Card({ row, asked }: { row: SceneRow; asked: boolean }) {
  const { name, builtin, problem, check } = row;
  const card = useRef<HTMLElement>(null);
  const [throwing, setThrowing] = useState(false);
  const close = useCallback(() => setThrowing(false), []);
  const [making, setMaking] = useState(false);
  const made = useCallback(() => setMaking(false), []);
  const { checking } = useSceneList();
  const used = useStatus((status) => status.sim && status.sim_scene === name, false);
  const count = useRecording((recording) => recording.datasets.filter(({ sim_scene }) => sim_scene === name).length);
  const noControl = useNoControl();
  const noChoice = useNoChoice();
  const title = problem ? name : sceneTitle(name);
  useEffect(() => { if (asked) { card.current?.focus(); card.current?.scrollIntoView?.({ block: "nearest" }); } }, [asked]);
  const choose = async () => { if (used || await chooseScene(name)) go("operate"); };
  const facts = [builtin ? words.builtin : row.modified !== null && words.changed(new Date(row.modified * 1000)), row.made_by && words.madeBy(row.made_by), words.datasets(count)].filter(Boolean).join(" · ");
  const state = checking === name ? <StatusDot tone="off" label={words.checking} /> : !check ? <StatusDot tone="off" label={words.unchecked} />
    : check.ok ? <StatusDot tone={check.problems.length ? "warn" : "ok"} label={words.passes} /> : <StatusDot tone="stop" label={words.fails} />;
  const why = used ? undefined : noChoice ?? undefined;
  return (
    <article ref={card} tabIndex={-1} aria-label={title} className={css.card}>
      {!problem && <ScenePicture version={`${name}.${row.revision}`} load={() => drawing(name)} />}
      <header className={css.head}><h2>{title}</h2>{!builtin && hasDraft(name) && <span className={css.draft}>{words.draft}</span>}{used && <span className={css.used}>{words.used}</span>}</header>
      {problem ? <p className={css.problem}>{words.broken(problem)}</p> : <p className={css.task}>{row.task}</p>}
      <p className={css.facts}>{facts}</p>
      {!builtin && !problem && <div className={css.check}>{state}
        {check && check.problems.length > 0 && <ul>{check.problems.map((one) => <li key={`${one.code}.${one.object}`}>{problemText(one)}</li>)}</ul>}</div>}
      <footer className={css.actions}>
        {!problem && <Button size="s" icon={ArrowRight} aria-label={used ? words.openLong : undefined} why={why} tucked={Boolean(why)} onClick={() => void choose()}>{used ? words.open : words.use}</Button>}
        {!problem && !builtin && <Button size="s" icon={PencilRuler} onClick={() => go(`scenes/edit/${name}`)}>{words.edit}</Button>}
        {!problem && !builtin && <Button size="s" icon={ShieldCheck} why={noControl ?? undefined} tucked disabled={checking !== null} busy={checking === name} onClick={() => void checkScene(name)}>{words.check}</Button>}
        {!problem && <Button size="s" icon={Clapperboard} why={noControl ?? (check && !check.ok ? words.make.fails : undefined)} tucked onClick={() => setMaking(true)}>{words.make.open}</Button>}
        {!problem && <Button size="s" icon={Copy} variant="quiet" why={noControl ?? undefined} tucked aria-label={words.copy} title={words.copy} onClick={() => void copyScene(name)} />}
        {!builtin && <Button size="s" variant="quiet" icon={Trash2} why={noControl ?? undefined} tucked aria-label={words.trash} title={words.trash} onClick={() => setThrowing(true)} />}
      </footer>
      {making && <Suspense><MakeEpisodes scene={name} onClose={made} /></Suspense>}
      {throwing && <Trash row={row} used={used} onClose={close} />}
    </article>
  );
}

/** The simulated scenes: the built-in ones and the user's own. */
export function Scenes({ open }: { open: string | undefined }) {
  const rows = useScenes(true);
  const { known, failed } = useSceneList();
  const noChoice = useNoChoice();
  const link = usePanel((panel) => panel.link);
  const [making, setMaking] = useState(false);
  const close = useCallback(() => setMaking(false), []);
  useEffect(() => { if (link === "open") void loadDatasets(); }, [link]);
  if (!known) {
    return failed ? <div className={css.page}><EmptyState title={words.failed} text={failed} action={<Button onClick={() => void loadScenes()}>{words.again}</Button>} /></div> : null;
  }
  return (
    <div className={css.page}>
      <div className={css.top}><p className={css.note}><Boxes size={16} strokeWidth={1.8} aria-hidden />{words.note}{noChoice && ` ${noChoice}`}</p>
        <Button variant="primary" icon={Plus} onClick={() => setMaking(true)}>{text.editor.create}</Button></div>
      {making && <Suspense><NewScene onClose={close} /></Suspense>}
      <div className={css.cards}>{rows.map((row) => <Card key={row.name} row={row} asked={row.name === open} />)}</div>
    </div>
  );
}
