import { useState } from "react";
import { command, useRefusal } from "../../state/arm";
import { titleOf } from "../../state/health";
import { notify } from "../../state/panel";
import { text } from "../../text/en";
import { Button, Dialog, Panel, StatusDot } from "../../ui";
import type { Part } from "./Arms";
import css from "./Diagnostics.module.css";

const words = text.diagnostics.calib;
export function Calibration({ status, robot }: Part) {
  const refused = useRefusal("calib_write");
  const [asked, setAsked] = useState<{ arm: string; generation: number } | null>(null); // for this device only
  const [busy, setBusy] = useState(false);
  const arms = Object.entries(status.calibration), wrong = arms.filter(([, { match }]) => match === false);
  const targets = wrong.length > 1 ? ["both"] : wrong.map(([arm]) => arm);
  const asking = asked?.generation === status.generation && targets.includes(asked.arm) ? asked.arm : null; // it may be right again meanwhile
  const nameOf = (arm: string) => (arm === "both" ? words.both : words.one(arm));
  async function write(arm: string) {
    setAsked(null); setBusy(true);
    if (await command("calib_write", { arm })) notify({ text: words.done, tone: "ok", source: "calib_write" });
    setBusy(false);
  }
  return (
    <Panel title={words.title}>
      {arms.map(([arm, { id, match }]) => (
        <div key={arm} className={css.row}><strong>{text.diagnostics.arms[arm] ?? arm}</strong><span className={css.mono}>{id ?? text.diagnostics.none}</span>
          <StatusDot tone={match === null ? "off" : match ? "ok" : "stop"} label={match === null ? words.unknown : match ? words.match : words.differs} /></div>))}
      {!arms.length && <p className={css.hint}>{words.unknown}</p>}
      {wrong.length > 0 && <>
        <div className={css.scroll}><table className={css.table}><caption>{words.differences}</caption>
          <thead><tr><th>{words.arm}</th><th>{words.joint}</th><th>{words.field}</th><th>{words.file}</th><th>{words.motor}</th></tr></thead>
          <tbody>{wrong.flatMap(([arm, { diff }]) => Object.entries(diff).flatMap(([joint, fields]) => Object.entries(fields).map(([field, [file, motor]]) => (
            <tr key={`${arm}/${joint}/${field}`}><td>{text.diagnostics.arms[arm] ?? arm}</td><td>{titleOf(robot, joint)}</td><td>{field}</td><td>{file ?? text.diagnostics.none}</td><td>{motor ?? text.diagnostics.none}</td></tr>))))}</tbody></table></div>
        <div className={css.row}>{targets.map((arm) => <Button key={arm} busy={busy} why={refused ?? undefined} onClick={() => setAsked({ arm, generation: status.generation })}>{words.write(nameOf(arm))}</Button>)}</div>
      </>}
      {asking && (
        <Dialog title={words.title2} onClose={() => setAsked(null)} actions={<><Button onClick={() => setAsked(null)}>{words.cancel}</Button>
          <Button variant="danger" disabled={refused !== null} onClick={() => void write(asking)}>{words.yes}</Button></>}>
          <p>{words.ask}</p><p>{words.limp}</p>
        </Dialog>
      )}
    </Panel>
  );
}
