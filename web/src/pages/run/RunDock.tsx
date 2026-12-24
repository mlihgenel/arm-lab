import { useCallback, useEffect, useState } from "react";
import { command } from "../../state/arm";
import { modelRequest, nextStep, policyOf, useChosen, useModels, useReadModels, type StepKey } from "../../state/models";
import { usePanel } from "../../state/panel";
import { text } from "../../text/en";
import { Button, Dialog } from "../../ui";
import { MainButton, useSettled } from "../operate/Dock";
import css from "../operate/Operate.module.css";

const words = text.run;
const MOVES: readonly StepKey[] = ["home", "start"];

/** Asked before the model moves the arm for the first time. It goes when that step is over. */
function Safe({ over, onYes, onClose }: { over: boolean; onYes: () => void; onClose: () => void }) {
  useEffect(() => { if (over) onClose(); }, [over, onClose]);
  return (
    <Dialog title={words.safeTitle} onClose={onClose} actions={<>
      <Button onClick={onClose}>{text.record.ask.cancel}</Button>
      <Button variant="primary" onClick={onYes}>{words.safeYes}</Button></>}>{words.safe}</Dialog>
  );
}

/** One button is always the next step: download, load, connect, go to the start, start. */
export function RunDock() {
  const panel = usePanel();
  const models = useModels();
  const { id, row } = useChosen();
  const [asked, setAsked] = useState<StepKey | null>(null);
  const [noting, setNoting] = useState(false);
  useReadModels();
  const step = nextStep(panel, models, id);
  const settled = useSettled(`${id} ${step.key}`);
  const close = useCallback(() => setAsked(null), []);
  const { status } = panel;
  const recording = status !== null && ["RECORDING", "RESETTING", "SAVING"].includes(status.state);
  if (recording) return <p className={css.doing} role="status"><strong>{text.operate.states[status.state]}</strong><a href="#/record">{text.record.goOn}</a></p>;
  if (models.rows && !models.rows.length) return <p className={css.doing} role="status"><strong>{text.operate.states[status?.state ?? "CONNECTING"]}</strong></p>;

  async function act(key: StepKey) {
    if (key === "connect") return command("connect");
    if (key === "home") return command("policy_home", { model: id });
    if (key === "start") return command("policy_start", { model: id, seconds: models.seconds, look_every_s: Number(models.look) });
    return modelRequest(`${encodeURIComponent(id!)}/${key}`);
  }
  const moves = MOVES.includes(step.key);
  const press = async () => { if (moves && !models.safe) setAsked(step.key); else await act(step.key); };
  const policy = policyOf(status, id);
  const still = policy?.state === "ready" && !["running", "thinking", "moving"].includes(step.key);
  const attempt = still ? policy.attempt : null;
  const ended = still ? policy.message || (attempt && policy.attempt_end ? words.ended[policy.attempt_end]!(Math.round(policy.attempt_s ?? 0)) : "") : "";
  const ask = Boolean(attempt && row && status?.operator && !row.tries.some((one) => one.id === attempt));
  async function note(worked: boolean) {
    setNoting(true);
    await modelRequest(`${encodeURIComponent(id!)}/try`, { attempt, worked });
    setNoting(false);
  }
  return <>
    <div className={css.doing} role="status">
      <strong>{ask ? words.ask : text.operate.states[status?.state ?? "CONNECTING"]}</strong>
      {ended && <span>{ended}</span>}
      {step.why ? <span>{step.why}</span> : !ended && words.notes[step.key] && <span>{words.notes[step.key]}</span>}
    </div>
    {ask && <>
      <Button size="l" busy={noting} onClick={() => void note(true)}>{words.worked}</Button>
      <Button size="l" busy={noting} onClick={() => void note(false)}>{words.didNot}</Button></>}
    {!["running", "thinking"].includes(step.key) && <MainButton settled={settled} action={{ label: step.label, off: step.off, run: press }} />}
    {asked && <Safe over={asked !== step.key || step.off} onClose={close} onYes={() => { setAsked(null); useModels.setState({ safe: true }); void act(asked); }} />}
  </>;
}
