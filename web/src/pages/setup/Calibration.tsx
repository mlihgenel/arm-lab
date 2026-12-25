import { useId, useState } from "react";
import { openCalibration } from "../../state/calibrate";
import { addFolder, checkArm, setId, writeFile } from "../../state/setup";
import { armCard, fileSaid, ROLES, type CalibFile, type Role, type SetupState } from "../../state/setupRules";
import { text } from "../../text/en";
import { Button, Dialog, Field, Panel, StatusDot } from "../../ui";
import type { Part } from "./Ports";
import css from "./Setup.module.css";

const words = text.setup;
const reading = ({ checking, writing }: SetupState) => ROLES.some((role) => checking[role] || writing[role]);

export function Calibration({ setup, off }: Part) {
  const [asked, setAsked] = useState<{ role: Role; file: CalibFile } | null>(null);
  const [folder, setFolder] = useState("");
  const { files, folderError, span, roles } = setup, still = off || reading(setup);
  const add = async () => { if (await addFolder(folder.trim())) setFolder(""); };
  return <>
    <header className={css.head}><h2>{words.calibrationTitle}</h2><p>{words.calibrationHelp}</p></header>
    <div className={css.arms}>{ROLES.map((role) => <Arm key={role} role={role} setup={setup} off={off} onWrite={(file) => setAsked({ role, file })} />)}</div>
    {span.map(({ joint, narrower, message }) => (
      <div key={joint} role="status" className={css.note}><p>{message}</p>
        {roles[narrower] && <Button size="s" disabled={still} onClick={() => openCalibration(narrower)}>{words.calibrateAgainRole(narrower)}</Button>}</div>))}
    <Panel title={words.extraTitle} collapsible closed>
      <p className={css.hint}>{words.extraHelp}</p>
      <p className={css.hint}>{words.calibDir}: <code className={css.path}>{files.dir}</code></p>
      {files.extra.length > 0 && <p className={css.hint}>{words.extraList(files.extra)}</p>}
      <Field label={words.calibDir} error={folderError || undefined}><input type="text" value={folder} spellCheck={false} disabled={off} onChange={({ target }) => setFolder(target.value)} /></Field>
      <Button size="s" className={css.start} disabled={off || !folder.trim()} onClick={() => void add()}>{words.extraAdd}</Button>
    </Panel>
    {asked && (
      <Dialog title={words.writeTitle(asked.file.id)} onClose={() => setAsked(null)} actions={<><Button onClick={() => setAsked(null)}>{words.cancel}</Button>
        <Button variant="primary" disabled={still || !roles[asked.role]} onClick={() => { void writeFile(asked.role, asked.file); setAsked(null); }}>{words.writeYes(asked.role)}</Button></>}>
        <p className={css.path}>{asked.file.path}</p>
        <p>{words.writeAsk(asked.file.id, asked.role)}</p>
      </Dialog>
    )}
  </>;
}

function Arm({ role, setup, off, onWrite }: Part & { role: Role; onWrite: (file: CalibFile) => void }) {
  const card = armCard(setup, role), { files, ids, checks, checking, writing } = setup, check = checks[role], list = check?.files ?? [];
  const unread = off || !setup.roles[role] || checking[role] || writing[role], name = useId();
  const [open, setOpen] = useState<boolean | null>(null); // as the person left it; until then open when a file must be chosen
  const shown = open ?? (["needs", "choose"].includes(card.kind) && list.length > 0);
  const inUse = files[`${role}_in_use`]?.[0];
  return (
    <section className={css.card} data-now={card.main || undefined}>
      <header><h3>{words[role]}</h3><StatusDot tone={card.tone} label={card.chip} /></header>
      <p role="status" className={card.kind === "error" ? css.bad : undefined}>{card.said}</p>
      <div className={css.row}>
        <Button variant={card.main ? "primary" : "default"} disabled={unread || reading(setup)} onClick={() => openCalibration(role)}>{card.kind === "ready" ? words.calibrateAgain : words.calibrate(role)}</Button>
        <Button variant="quiet" disabled={unread} busy={checking[role]} onClick={() => void checkArm(role)}>{checking[role] ? words.reading : check ? words.readAgain : words.readArm}</Button>
      </div>
      <details open={shown} onToggle={({ currentTarget }) => { if (currentTarget.open !== shown) setOpen(currentTarget.open); }}>
        <summary>{words.files(check ? list.length : files[role].length)}</summary>
        <ul className={css.list}>{list.map((file) => (
          <li key={file.path}>
            <label title={file.path}><input type="radio" name={name} checked={ids[role].trim() === file.id} disabled={off} onChange={() => void setId(role, file.id)} /><span>{file.id}<small>{fileSaid(file)}</small></span></label>
            {!file.match && !file.error && <Button size="s" disabled={unread} aria-label={words.writeNamed(file.id)} onClick={() => onWrite(file)}>{words.writeToMotors}</Button>}
          </li>))}</ul>
        <Field label={words[`${role}Id`]} hint={!check && files[role].length > 1 ? words.severalCalib(inUse) : undefined}>
          <input type="text" list={`${name}-files`} value={ids[role]} disabled={off} spellCheck={false} onChange={({ target }) => void setId(role, target.value)} /></Field>
        <datalist id={`${name}-files`}>{files[role].map((id) => <option key={id} value={id} />)}</datalist>
      </details>
    </section>
  );
}
