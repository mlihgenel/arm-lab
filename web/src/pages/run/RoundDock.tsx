import { useCallback, useState } from "react";
import { useReadModels, useModels, type StepKey } from "../../state/models";
import { usePanel } from "../../state/panel";
import { beginRunAll, label, nextItem, noteTry, obstacle, pendingRun, roundStep, useRounds, useWatchRound, type Round } from "../../state/rounds";
import { text } from "../../text/en";
import { Button } from "../../ui";
import { MainButton, useSettled } from "../operate/Dock";
import css from "../operate/Operate.module.css";
import { ResultDialog } from "./ResultDialog";
import { Safe } from "./Safe";
import { useRoundRunner } from "./useRoundRunner";

const words = text.round;

/** The next step of the round. On the real arm every move is a press of a person. */
export function RoundDock() {
  const round = useRounds((rounds) => rounds.open.round);
  useReadModels();
  useWatchRound();
  if (!round) return <p className={css.doing} role="status" />;
  if (round.by === "exam") {
    if (round.closed_at) return <p className={css.doing} role="status"><strong>{words.ended}</strong></p>;
    return (
      <>
        <div className={css.doing} role="status">
          <strong>{text.exam.auto}</strong>
          <span>{text.exam.runningNote}</span>
        </div>
        {round.job && <a href={`#/activity/${encodeURIComponent(round.job)}`}>{text.exam.openJob}</a>}
      </>
    );
  }
  if (round.closed_at) return <p className={css.doing} role="status"><strong>{words.ended}</strong></p>;
  return <Tries round={round} />;
}

function Tries({ round }: { round: Round }) {
  const panel = usePanel();
  const rows = useModels((models) => models.rows);
  const { runAll, safe } = useRounds();
  const [asked, setAsked] = useState<StepKey | null>(null);
  const [why, setWhy] = useState(false);
  const [noting, setNoting] = useState(false);
  const { status } = panel;
  const item = nextItem(round);
  const pending = pendingRun(round, status);
  const step = item && roundStep(panel, rows, round, item);
  const act = useRoundRunner(round, item, step, pending);
  const settled = useSettled(`${item?.n} ${round.tries.length} ${step?.key} ${pending?.attempt}`);
  const close = useCallback(() => setAsked(null), []);
  if (!item || !step) return null;

  const busy = ["running", "thinking", "moving"].includes(step.key);
  const moves = step.key === "home" || step.key === "start";
  const press = async () => { if (moves && !safe) setAsked(step.key); else await act(); };
  async function note(worked: boolean | null) {
    setNoting(true);
    await noteTry(pending!.n, pending!.attempt, { worked });
    setNoting(false);
  }
  if (pending) {
    const broke = pending.end === "problem";
    const how = pending.end ? text.run.ended[pending.end]!(Math.round(pending.seconds)) : "";
    const mine = Boolean(status?.operator) && !runAll;
    return <>
      <div className={css.doing} role="status"><strong>{broke ? words.now(pending.n + 1, round.plan.length) : text.run.ask}</strong>
        <span>{broke ? words.problem : how}</span>{broke && pending.message && <span>{pending.message}</span>}</div>
      {mine && (broke ? <Button size="l" busy={noting} onClick={() => void note(null)}>{words.redo}</Button> : <>
        <Button size="l" busy={noting} onClick={() => void note(true)}>{text.run.worked}</Button>
        <Button size="l" busy={noting} onClick={() => setWhy(true)}>{text.run.didNot}</Button></>)}
      {why && <ResultDialog n={pending.n} attempt={pending.attempt} onClose={() => setWhy(false)} />}
    </>;
  }
  const mayRunAll = round.target === "sim" && status !== null && panel.link === "open" && status.operator && status.state === "IDLE" && !obstacle(round, status) && !runAll;
  return <>
    <div className={css.doing} role="status">
      <strong>{words.now(item.n + 1, round.plan.length)}</strong>
      <span>{label(round, item.model)}{round.target !== "sim" && !busy && ` · ${words.put(item.place)}`}</span>
      {step.why ? <span>{step.why}</span> : runAll ? <span>{words.runningAll}</span> : text.run.notes[step.key] && <span>{text.run.notes[step.key]}</span>}
    </div>
    {mayRunAll && <Button size="l" onClick={beginRunAll}>{words.runAll}</Button>}
    {!busy && !runAll && <MainButton settled={settled} action={{ label: step.label, off: step.off, run: press }} />}
    {asked && <Safe over={asked !== step.key || step.off} onClose={close} onYes={() => { setAsked(null); useRounds.setState({ safe: true }); void act(); }} />}
  </>;
}
