import { useAssistantList } from "../../state/assistant";
import { text } from "../../text/en";
import { Button, StatusDot } from "../../ui";
import css from "./Activity.module.css";

const words = text.activity.assistant;
const history = text.activity.history;

export function AssistantCalls() {
  const { rows, failed, reload } = useAssistantList("calls");
  return <section className={css.panel}>
    <div className={css.line}>
      <p className={css.hint}>{words.note}</p>
      <a className={css.end} href="#/settings/assistant">{words.keys}</a>
    </div>
    {failed ? <p role="alert" className={css.error}>{words.failed}
      <Button size="s" onClick={reload}>{text.activity.tryAgain}</Button></p> :
      !rows ? <p role="status">{text.activity.loading}</p> :
      !rows.length ? <p>{words.empty}</p> :
      <div className={css.scroll}>
        <table className={css.table}>
          <thead><tr><th>{history.columns.time}</th><th>{words.call}</th>
            <th style={{ whiteSpace: "nowrap" }}>{history.columns.result}</th></tr></thead>
          <tbody>{rows.map((row, i) => <tr key={`${row.t}-${i}`}>
            <td className={css.mono}>{new Date(row.t * 1000).toLocaleString()}</td>
            <td><span className={css.mono}>{row.tool}</span><br />{row.key}
              {row.note && <p className={css.hint}>{row.note}</p>}</td>
            <td><StatusDot tone={row.ok ? "ok" : "stop"} label={row.ok ? history.ok : history.problem} /></td>
          </tr>)}</tbody>
        </table>
      </div>}
  </section>;
}
