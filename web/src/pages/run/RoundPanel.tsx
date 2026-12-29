import { useState } from "react";
import { AskAbout } from "../../chat/AskAbout";
import { useStatus } from "../../state/panel";
import { closeRound, csv, loadRound, resultOf, useReadRound, useRounds, type Round, type Try } from "../../state/rounds";
import { text } from "../../text/en";
import { Button, Dialog, Panel } from "../../ui";
import record from "../record/Record.module.css";
import { ResultDialog } from "./ResultDialog";
import css from "./Round.module.css";
import { RoundReport } from "./RoundReport";

const words = text.round;
const said = (one: Try) => (one.worked ? text.run.worked : one.why ? words.why[one.why] : words.failed);

function save(name: string, type: string, body: string) {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([body], { type }));
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 10_000);
}

function Squares({ round, onPick }: { round: Round; onPick: (one: Try) => void }) {
  const operator = useStatus((status) => status.operator, false);
  const editable = operator && round.by !== "exam";
  const next = round.closed_at ? null : round.plan.find(({ n }) => !resultOf(round, n))?.n;
  return (
    <ul className={css.squares}>
      {round.plan.map(({ n }) => {
        const one = resultOf(round, n);
        const name = words.tryName(n + 1, one ? said(one) : words.waiting);
        return <li key={n}><button type="button" aria-label={name} title={one?.note ? `${name} (${one.note})` : name} disabled={!one || !editable}
          data-state={one ? (one.worked ? "worked" : "failed") : n === next ? "now" : undefined} onClick={() => one && editable && onPick(one)}>{n + 1}</button></li>;
      })}
    </ul>
  );
}

/** The open round: how far it is, every result, and the report. */
export function RoundPanel({ id }: { id: string }) {
  useReadRound(id);
  const { round, report, problem } = useRounds((rounds) => rounds.open);
  const operator = useStatus((status) => status.operator, false);
  const [picked, setPicked] = useState<Try | null>(null);
  const [ending, setEnding] = useState(false);
  const leave = <a className={css.link} href="#/run">{words.leave}</a>;
  if (problem) return <Panel title={words.title} tone="glass"><p role="status" className={record.refused}>{problem}</p><div className={css.row}><Button size="s" onClick={() => void loadRound(id)}>{words.again}</Button>{leave}</div></Panel>;
  if (!round || !report) return <Panel title={words.title} tone="glass"><p className={record.fact}>{words.reading}</p>{leave}</Panel>;
  const secret = round.blind && !round.closed_at;
  const exam = round.by === "exam";
  const done = round.plan.length - report.left;
  const unfinished = Boolean(round.closed_at && report.left > 0);
  const file = `round-${round.id}`;
  return <>
    <Panel title={round.title} tone="glass">
      <p className={record.fact}>
        {words.targets[round.target]}{exam && ` · ${text.exam.auto}`} · {words.progress(done, round.plan.length)}
        {round.closed_at && ` · ${unfinished ? text.exam.notFinished : words.over}`}
      </p>
      <Squares round={round} onPick={setPicked} />
      <div className={css.row}>
        {!round.closed_at && !exam && <Button size="s" disabled={!operator} onClick={() => setEnding(true)}>{words.close}</Button>}
        {!secret && done > 0 && <AskAbout message={text.chat.about.round(round.title)} />}
        {leave}
      </div>
    </Panel>
    <Panel title={words.results} tone="glass">
      {secret ? <p className={record.fact}>{words.hidden}</p> : <>
        <RoundReport round={round} report={report} />
        <div className={css.row}>
          <Button size="s" onClick={() => save(`${file}.csv`, "text/csv", csv(round))}>{words.csv}</Button>
          <Button size="s" onClick={() => save(`${file}.json`, "application/json", JSON.stringify(round, null, 2))}>{words.json}</Button>
        </div></>}
    </Panel>
    {!exam && picked && <ResultDialog n={picked.n} attempt={picked.attempt} known={picked} over={Boolean(round.closed_at)} onClose={() => setPicked(null)} />}
    {ending && <Dialog title={words.closeAsk} onClose={() => setEnding(false)} actions={<>
      <Button onClick={() => setEnding(false)}>{text.record.ask.cancel}</Button>
      <Button variant="primary" onClick={() => { setEnding(false); void closeRound(); }}>{words.close}</Button></>}>{words.closeNote(report.left)}</Dialog>}
  </>;
}
