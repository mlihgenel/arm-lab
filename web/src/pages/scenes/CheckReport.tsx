import { CircleAlert, CircleCheck, TriangleAlert } from "lucide-react";
import { problemText, type Report } from "../../state/scenes";
import { text } from "../../text/en";
import { Panel } from "../../ui";
import css from "./Editor.module.css";
import { find } from "./draft";
import type { SceneFile } from "./catalog";
import { edits } from "./useDraft";

const words = text.editor;

/** What the check found. A problem of a thing selects that thing. */
export function CheckReport({ report, older, scene }: { report: Report; older: boolean; scene: SceneFile }) {
  const { ok, problems, picture } = report;
  return (
    <Panel title={words.report} tone="glass">
      <p className={css.verdict} data-ok={ok}>{ok ? <CircleCheck size={18} strokeWidth={1.8} aria-hidden /> : <CircleAlert size={18} strokeWidth={1.8} aria-hidden />}{ok ? words.ok : words.notOk}</p>
      {older && <p className={css.note}>{words.older}</p>}
      {problems.map((one) => {
        const said = <>{one.blocking ? <CircleAlert size={16} strokeWidth={1.8} aria-hidden /> : <TriangleAlert size={16} strokeWidth={1.8} aria-hidden />}<span>{problemText(one)}</span></>;
        const key = `${one.code}.${one.object}`;
        return find(scene, one.object) ? <button key={key} type="button" className={css.problem} data-blocking={one.blocking} onClick={() => edits.select(one.object)}>{said}</button>
          : <p key={key} className={css.problem} data-blocking={one.blocking}>{said}</p>;
      })}
      {picture && <img className={css.picture} src={`data:image/jpeg;base64,${picture}`} alt={words.picture} title={words.picture} />}
    </Panel>
  );
}
