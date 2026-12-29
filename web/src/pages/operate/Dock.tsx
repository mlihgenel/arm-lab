import { useEffect, useState, type MouseEvent } from "react";
import type { CommandType, PanelStatus } from "../../api/types.gen";
import { chooseScene, command, leaderAway, refusal, sceneRefusal, stop, stoppable, switching, useRefusal } from "../../state/arm";
import type { Page } from "../../routes";
import { movableNow } from "../../state/byHand";
import { useNoLeader } from "../../state/config";
import { usePanel, useStatus } from "../../state/panel";
import { endRunAll, useRounds } from "../../state/rounds";
import { useStuck } from "../../state/stuck";
import { text } from "../../text/en";
import { Button } from "../../ui";
import css from "./Operate.module.css";
import { ReplayDock } from "./ReplayDock";
import { RecordDock } from "../record/RecordDock";
import { RunDock } from "../run/RunDock";
import { SaveRest } from "./SaveRest";

const words = text.operate;
const SETTLE_MS = 800;

interface Action {
  type?: CommandType; // its refusal is the reason why not; without it the caller says so
  label: string; args?: Record<string, unknown>;
  run?: () => Promise<unknown>; // instead of sending the command as it is
  off?: boolean; tucked?: boolean; // not now; its reason stands elsewhere
}

/** False for a moment after `step` changed. */
export function useSettled(step: string) {
  const [settled, setSettled] = useState(step);
  useEffect(() => {
    const timer = setTimeout(() => setSettled(step), SETTLE_MS);
    return () => clearTimeout(timer);
  }, [step]);
  return settled === step;
}

/** The one large button. It changes its meaning in place, so it waits a moment after each change
 * and ignores the second click of a double click: that was meant for the action before. */
export function MainButton({ action, settled }: { action: Action; settled: boolean }) {
  const refused = usePanel((panel) => (action.type ? refusal(action.type, panel) : null));
  const [busy, setBusy] = useState(false);
  async function press(event: MouseEvent) {
    if (event.detail > 1) return;
    setBusy(true);
    await (action.run ?? (async () => { if (action.type) await command(action.type, action.args); }))();
    setBusy(false);
  }
  return <Button variant="primary" size="l" className={action.off || refused ? undefined : css.main} busy={busy} disabled={!settled || action.off} tucked={action.tucked} why={refused ?? undefined} onClick={(event) => void press(event)}>{action.label}</Button>;
}

/** For a simulated arm that was connected while its leader was not plugged in. */
export function LeaderButton() {
  const missing = useStatus((status) => status.leader_missing && status.state === "IDLE", false);
  const refused = useRefusal("sim_leader");
  const [busy, setBusy] = useState(false);
  async function connect() {
    setBusy(true);
    await command("sim_leader");
    setBusy(false);
  }
  return missing && <Button size="l" busy={busy} why={refused ?? undefined} tucked onClick={() => void connect()}>{words.useLeader}</Button>;
}

function doing(status: PanelStatus): string {
  if (status.state === "PARKING" && status.job.phase === "to_start") return words.toStart;
  if (status.state === "PARKING" && status.job.phase === "by_hand") return words.byHand;
  if (status.state === "TELEOP" && status.job.phase === "approach") return words.approach;
  return words.states[status.state] ?? status.state;
}

export function Actions({ settled }: { settled: boolean }) {
  const state = useStatus((status) => status.state, "CONNECTING");
  const label = useStatus(doing, text.link.connecting);
  const sim = useStatus((status) => status.sim, false);
  const rested = useStatus((status) => status.rest.valid, false);
  const noRest = useRefusal("rest_go");
  const noLeader = useNoLeader();
  const sliders = useStatus(movableNow, false);
  const away = useStatus(leaderAway, false);
  const alone = useStatus((status) => status.leader_missing, false);
  const stuck = useStuck();
  const noScene = usePanel(sceneRefusal);
  const scene = useStatus((status) => status.sim_scene, null) ?? "cube";
  const [saving, setSaving] = useState(false);
  const main: Action | null = state === "DISCONNECTED" ? { type: "connect", label: words.connect }
    : state === "ERROR" ? { type: "connect", label: words.again }
    : state === "IDLE" && !alone ? { type: "teleop_start", label: words.teleop } : null;
  const note = state === "DISCONNECTED" ? (sim ? (noLeader ? words.noLeader : away ? words.leaderAway : words.simNote) : words.connectNote)
    : stuck ? text.sim.stuck
    : state === "TELEOP" && noLeader ? words.stillLeader
    : state === "IDLE" && alone ? (away ? words.alone : words.leaderBack)
    : state === "IDLE" && sliders ? words.sliders
    : state === "ESTOP" ? text.why.states.ESTOP : "";
  const recording = ["RECORDING", "RESETTING", "SAVING"].includes(state);
  return <>
    <p className={css.doing} role="status"><strong>{label}</strong>{note && <span>{note}</span>}{recording && <a href="#/record">{text.record.goOn}</a>}{state === "POLICY" && <a href="#/run">{text.run.goOn}</a>}</p>
    {state === "IDLE" && !noRest && (rested
      ? <Button size="l" onClick={() => void command("rest_go")}>{words.rest}</Button>
      : <Button size="l" onClick={() => setSaving(true)}>{words.saveRest}</Button>)}
    <LeaderButton />
    {stuck && <Button size="l" why={noScene ?? undefined} tucked onClick={() => void chooseScene(scene)}>{text.sim.restart}</Button>}
    {main && <MainButton action={main} settled={settled} />}
    {saving && <SaveRest onClose={() => setSaving(false)} />}
  </>;
}

/** The agent changes from one arm to the other: which step, and nothing to press but Stop. */
function Switching() {
  const change = useStatus((status) => status.switch, null);
  if (!change) return null;
  const words = text.target;
  return <p className={css.doing} role="status"><strong>{change.temporary ? words.toTemporary : change.scene ? words.toScene : change.to === "sim" ? words.toSim : words.toReal}</strong>
    <span>{change.step === "starting" && change.scene ? words.startingScene : change.step === "starting" && change.to === "real" ? words.startingReal : words.steps[change.step]}</span></p>;
}

/** What the arm does and what it can do next. Stop keeps its place and never needs control. */
export function Dock({ page }: { page: Page }) {
  const state = useStatus((status) => status.state, "DISCONNECTED");
  const replay = useStatus((status) => Boolean(status.replay.id), false);
  const settled = useSettled(useStatus((status) => `${state} ${status.job.phase} ${status.replay.id} ${status.replay.at_start}`, ""));
  const discards = useStatus((status) => status.job.phase === "recording", false);
  const changing = useStatus(switching, false);
  const assistant = useStatus((status) => status.assistant.moving, null);
  const runAll = useRounds((rounds) => rounds.runAll); // also between two tries, when nothing moves
  const moving = state === "REPLAY" || state === "PARKING";
  const recording = ["RECORDING", "RESETTING", "SAVING", "TELEOP", "POLICY"].includes(state);
  return <>
    {changing ? <Switching /> : assistant ? <p className={css.doing} role="status"><strong>{text.assistant.moving(assistant)}</strong><span>{text.assistant.taken}</span></p> : page === "run" ? <RunDock /> : page === "record" && !(replay && moving) ? <RecordDock settled={settled} /> : replay && !recording ? <ReplayDock settled={settled} /> : <Actions settled={settled} />}
    <Button size="l" className={css.stop} disabled={!stoppable(state) && !changing && !runAll} onClick={() => { endRunAll(); void stop(); }}>{discards ? text.stop.discard : text.stop.label}</Button>
  </>;
}
