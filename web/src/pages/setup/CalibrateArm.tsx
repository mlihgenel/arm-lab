import { useMemo } from "react";
import type { RobotJoint } from "../../api/types.gen";
import { RecordedArm } from "../../stage/RecordedArm";
import { setCalibration, useCalibration } from "../../state/calibrate";
import { useRobot } from "../../state/robot";
import { useSetup } from "../../state/setup";
import { calPose, calProgress, calRows, calView, type Calibrating, type CalView, type Role } from "../../state/setupRules";
import { text } from "../../text/en";
import { Field } from "../../ui";
import css from "./Setup.module.css";

const words = text.setup;
const NUMBER: Partial<Record<CalView, number>> = { prepare: 1, middle: 2, range: 3, save: 4 };
const NONE = {}; // nothing is commanded here: a person moves the arm

export function CalibrateArm({ role, off }: { role: Role; off: boolean }) {
  const { status, error, moving, unsure } = useCalibration(), view = calView(status), joints = useRobot()?.joints;
  const pose = useMemo(() => calPose(status, joints ?? []), [status, joints]);
  const names = useMemo(() => (joints ?? []).map(({ name }) => name), [joints]);
  const copy = !status?.homed;
  return <>
    <header className={css.head}><h2>{words.calTitle(role)}</h2><p role="status">{words.calStepOf(NUMBER[view] ?? 0, words.calSteps[view]!)}</p></header>
    <div className={css.calibrate}>
      <figure>
        <div className={css.arm3d}>{joints && <RecordedArm joints={names} measured={pose} command={NONE} gripperTurn={0} label={copy ? words.middle3d : words.arm3d(role)} marked={moving} />}</div>
        {view !== "saved" && view !== "stopped" && <figcaption>{copy ? words.calPoseCopy : words.calLive}</figcaption>}
      </figure>
      <div className={css.task}>
        <Task view={view} role={role} off={off} status={status} joints={joints ?? []} />
        {unsure && <p role="alert" className={css.note}>{words.calUnsureText}</p>}
        {error && <p role="alert" className={css.bad}>{error}</p>}
      </div>
    </div>
  </>;
}

function Task({ view, role, off, status, joints }: { view: CalView; role: Role; off: boolean; status: Calibrating | null; joints: RobotJoint[] }) {
  const { held } = useCalibration();
  if (view === "prepare") return <>
    <h3>{words.calPrepareTitle[role]}</h3>
    <p className={css.note}>{words.calLimp[role]}</p>
    <ol>{words.calPlan.map((line) => <li key={line}>{line}</li>)}</ol>
    <p className={css.hint}>{words.calIntro}</p>
    <label className={css.check}><input type="checkbox" checked={held} disabled={off} onChange={({ target }) => setCalibration({ held: target.checked })} /><span>{words.calHold(role)}</span></label>
  </>;
  if (view === "middle") return <>
    <h3>{words.calMiddleTitle}</h3>
    <ul>{words.calMiddle.map((line) => <li key={line}>{line}</li>)}</ul>
    <p className={css.hint}>{words.calMiddleNote}</p>
    <p className={css.note}>{words.calHomedWarning}</p>
  </>;
  if (view === "saved") return <>
    <h3>{words.calSavedTitle}</h3>
    <p className={css.path}>{words.calSaved(status?.result?.path ?? "")}</p>
    {status?.result?.backup && <p className={css.path}>{words.calBackup(status.result.backup)}</p>}
  </>;
  if (view === "stopped") return <>
    <h3>{status?.homed ? words.calStoppedTitle(role) : words.calStoppedEarly}</h3>
    <p role="alert" className={css.bad}>{status?.message} {words.calUnchanged}</p>
    {status?.homed && <p>{words.calStoppedText}</p>}
    <p className={css.note}>{words.calPutDown}</p>
  </>;
  return <Ranges view={view} role={role} off={off} status={status!} joints={joints} />;
}

const place = (deg: number) => `${Math.min(100, Math.max(0, (deg + 180) / 3.6))}%`; // on a scale of a full turn
function Ranges({ view, role, off, status, joints }: { view: CalView; role: Role; off: boolean; status: Calibrating; joints: RobotJoint[] }) {
  const { id, overwrite, moving } = useCalibration(), taken = useSetup(({ files }) => files[role].includes(id.trim()));
  const rows = calRows(status, joints, moving), { done, total, note } = calProgress(rows), { calCols } = words;
  return <>
    <h3>{view === "range" ? words.calRangeTitle : words.calSaveTitle}</h3>
    {view === "range" && <p className={css.hint}>{words.calRangeText}</p>}
    <table className={css.ranges}>
      <thead><tr><th scope="col">{calCols.joint}</th><th scope="col" className={css.wide}>{calCols.range}</th><th scope="col">{calCols.degrees}</th><th scope="col">{calCols.state}</th></tr></thead>
      <tbody>{rows.map((row) => (
        <tr key={row.name} data-moving={row.moving || undefined} data-state={row.state}>
          <th scope="row">{row.title}</th>
          <td className={css.wide}>{row.state !== "skip" && <span className={css.bar} aria-hidden><i style={{ left: place(row.low), right: `calc(100% - ${place(row.high)})` }} /><b style={{ left: place(row.at) }} /></span>}</td>
          <td className={css.degrees}>{row.range}</td><td>{row.said}</td>
        </tr>))}</tbody>
    </table>
    {view === "range" ? <p><b>{words.calDoneOf(done, total)}</b> {words.calJointsDone}</p> : <>
      <Field label={words.calId}><input type="text" value={id} disabled={off} spellCheck={false} onChange={({ target }) => setCalibration({ id: target.value, overwrite: false })} /></Field>
      {taken && <label className={css.check}><input type="checkbox" checked={overwrite} disabled={off} onChange={({ target }) => setCalibration({ overwrite: target.checked })} /><span>{words.calOverwrite}</span></label>}
      <p className={css.hint}>{words.calSaveNote}</p></>}
    {note && <p className={css.warn}>{note}</p>}
  </>;
}
