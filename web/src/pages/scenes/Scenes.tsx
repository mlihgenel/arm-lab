import { ArrowRight, Boxes, Copy, ShieldCheck, Trash2 } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { go } from "../../routes";
import { command, refusal } from "../../state/arm";
import { usePanel, useStatus } from "../../state/panel";
import { loadDatasets, useRecording } from "../../state/recording";
import { checkScene, copyScene, loadScenes, problemText, sceneTitle, trashScene, useSceneList, useScenes, type SceneRow } from "../../state/scenes";
import { text } from "../../text/en";
import { Button, Dialog, EmptyState, StatusDot } from "../../ui";
import css from "./Scenes.module.css";

const words = text.scenes;

/** Why this scene cannot be simulated next. */
function useNoChoice() {
  return usePanel((panel) => (panel.link !== "open" ? text.why.link : panel.status && !panel.status.sim ? words.realArm
    : panel.status?.operator && !["", "DISCONNECTED"].includes(panel.status.state) ? text.sim.sceneNote : refusal("sim_scene", panel)));
}

const useNoControl = () => usePanel(({ link, status }) => (link !== "open" ? text.why.link : status?.operator ? null : text.why.control));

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

function Card({ row, asked }: { row: SceneRow; asked: boolean }) {
  const { name, builtin, problem, check } = row;
  const card = useRef<HTMLElement>(null);
  const [throwing, setThrowing] = useState(false);
  const close = useCallback(() => setThrowing(false), []);
  const { checking } = useSceneList();
  const used = useStatus((status) => status.sim && status.sim_scene === name, false);
  const count = useRecording((recording) => recording.datasets.filter(({ sim_scene }) => sim_scene === name).length);
  const noControl = useNoControl();
  const noChoice = useNoChoice();
  const title = problem ? name : sceneTitle(name);
  useEffect(() => { if (asked) { card.current?.focus(); card.current?.scrollIntoView?.({ block: "nearest" }); } }, [asked]);
  const choose = async () => { if (used || await command("sim_scene", { scene: name })) go("operate"); };
  const facts = [builtin ? words.builtin : row.modified !== null && words.changed(new Date(row.modified * 1000)), words.datasets(count)].filter(Boolean).join(" · ");
  const state = checking === name ? <StatusDot tone="off" label={words.checking} /> : !check ? <StatusDot tone="off" label={words.unchecked} />
    : check.ok ? <StatusDot tone={check.problems.length ? "warn" : "ok"} label={words.passes} /> : <StatusDot tone="stop" label={words.fails} />;
  const why = used ? undefined : noChoice ?? undefined;
  return (
    <article ref={card} tabIndex={-1} aria-label={title} className={css.card}>
      <header className={css.head}><h2>{title}</h2>{used && <span className={css.used}>{words.used}</span>}</header>
      {problem ? <p className={css.problem}>{words.broken(problem)}</p> : <p className={css.task}>{row.task}</p>}
      <p className={css.facts}>{facts}</p>
      {!builtin && !problem && <div className={css.check}>{state}
        {check && check.problems.length > 0 && <ul>{check.problems.map((one) => <li key={`${one.code}.${one.object}`}>{problemText(one)}</li>)}</ul>}</div>}
      <footer className={css.actions}>
        {!problem && <Button size="s" icon={ArrowRight} aria-label={used ? words.openLong : undefined} why={why} tucked={Boolean(why)} onClick={() => void choose()}>{used ? words.open : words.use}</Button>}
        {!problem && !builtin && <Button size="s" icon={ShieldCheck} why={noControl ?? undefined} tucked disabled={checking !== null} busy={checking === name} onClick={() => void checkScene(name)}>{words.check}</Button>}
        {!problem && <Button size="s" icon={Copy} why={noControl ?? undefined} tucked onClick={() => void copyScene(name)}>{words.copy}</Button>}
        {!builtin && <Button size="s" variant="quiet" icon={Trash2} why={noControl ?? undefined} tucked aria-label={words.trash} title={words.trash} onClick={() => setThrowing(true)} />}
      </footer>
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
  useEffect(() => { if (link === "open") void loadDatasets(); }, [link]);
  if (!known) {
    return failed ? <div className={css.page}><EmptyState title={words.failed} text={failed} action={<Button onClick={() => void loadScenes()}>{words.again}</Button>} /></div> : null;
  }
  return (
    <div className={css.page}>
      <p className={css.note}><Boxes size={16} strokeWidth={1.8} aria-hidden />{words.note}{noChoice && ` ${noChoice}`}</p>
      <div className={css.cards}>{rows.map((row) => <Card key={row.name} row={row} asked={row.name === open} />)}</div>
    </div>
  );
}
