import { useEffect, useState } from "react";
import type { Model } from "../../state/models";
import { usePanel, useStatus } from "../../state/panel";
import { loadRounds, useRounds } from "../../state/rounds";
import { text } from "../../text/en";
import { Button, Panel } from "../../ui";
import record from "../record/Record.module.css";
import css from "./Round.module.css";
import { RoundDialog } from "./RoundDialog";

const words = text.round;

export function RoundList({ models }: { models: Model[] }) {
  const { rows, broken, failed } = useRounds();
  const link = usePanel((panel) => panel.link);
  const operator = useStatus((status) => status.operator, false);
  const [making, setMaking] = useState(false);
  useEffect(() => { if (link === "open") void loadRounds(); }, [link]);
  return (
    <Panel title={words.title} tone="glass">
      {failed && <p role="status" className={record.refused}>{words.listFailed}</p>}
      {rows?.length ? <ul className={css.rounds}>{rows.map((row) => (
        <li key={row.id}><a href={`#/run/round/${row.id}`}><strong>{row.title}</strong>
          <span>{words.targets[row.target]} · {words.progress(row.done, row.total)}{row.closed_at && ` · ${words.over}`}</span></a></li>))}</ul>
        : <p className={record.fact}>{words.about}</p>}
      {broken.map((file) => <p key={file} className={record.fact}>{words.broken(file)}</p>)}
      <div className={css.row}><Button size="s" disabled={!operator} onClick={() => setMaking(true)}>{words.make}</Button>
        {failed && <Button size="s" onClick={() => void loadRounds()}>{words.again}</Button>}</div>
      {making && <RoundDialog rows={models} onClose={() => setMaking(false)} />}
    </Panel>
  );
}
