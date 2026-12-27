import { useEffect, useState } from "react";
import type { Model } from "../../state/models";
import { usePanel, useStatus } from "../../state/panel";
import { loadRounds, useRounds } from "../../state/rounds";
import { text } from "../../text/en";
import { Button, Panel } from "../../ui";
import { shortDate } from "../activity/jobFormat";
import record from "../record/Record.module.css";
import { ExamDialog } from "./ExamDialog";
import css from "./Round.module.css";
import { RoundDialog } from "./RoundDialog";

const words = text.round;

export function RoundList({ models }: { models: Model[] }) {
  const { rows, broken, failed } = useRounds();
  const link = usePanel((panel) => panel.link);
  const operator = useStatus((status) => status.operator, false);
  const [making, setMaking] = useState(false);
  const [testing, setTesting] = useState(false);
  useEffect(() => { if (link === "open") void loadRounds(); }, [link]);
  return (
    <Panel title={words.title} tone="glass">
      {failed && <p role="status" className={record.refused}>{words.listFailed}</p>}
      {rows?.length ? <ul className={css.rounds}>{rows.map((row) => {
        const when = shortDate(row.created_at);
        const names = row.model_names?.length ? row.model_names.join(" · ") : "";
        return (
          <li key={row.id}><a href={`#/run/round/${row.id}`}>
            <strong>{row.title}</strong>
            {names && <span>{names}</span>}
            <span>{when && `${when} · `}{words.targets[row.target]}{row.by === "exam" && ` · ${text.exam.auto}`} · {words.progress(row.done, row.total)}{row.closed_at && ` · ${row.done < row.total ? text.exam.notFinished : words.over}`}</span>
          </a></li>
        );
      })}</ul>
        : <p className={record.fact}>{words.about}</p>}
      {broken.map((file) => <p key={file} className={record.fact}>{words.broken(file)}</p>)}
      <div className={css.row}>
        <Button size="s" disabled={!operator} onClick={() => setMaking(true)}>{words.make}</Button>
        <Button size="s" disabled={!operator} onClick={() => setTesting(true)}>{text.exam.button}</Button>
        {failed && <Button size="s" onClick={() => void loadRounds()}>{words.again}</Button>}
      </div>
      {making && <RoundDialog rows={models} onClose={() => setMaking(false)} />}
      {testing && <ExamDialog rows={models} onClose={() => setTesting(false)} />}
    </Panel>
  );
}
