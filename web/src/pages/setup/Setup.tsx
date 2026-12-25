import { ArrowLeft, ArrowRight } from "lucide-react";
import { useState } from "react";
import { calibrateNext, cancelCalibration, closeCalibration, saveCalibrated, useCalibration } from "../../state/calibrate";
import { useConfig } from "../../state/config";
import { usePanel, useStatus } from "../../state/panel";
import { useRobot } from "../../state/robot";
import { beginFirstSetup, beginSetup, goTo, leaveSetup, next, setupLocked, useSetup } from "../../state/setup";
import { beginWhy, busy, calMain, needsCalibration, nextNote, nextWhy, STEPS, type Role } from "../../state/setupRules";
import { useReadSetup } from "../../state/setupSession";
import { text } from "../../text/en";
import { Button, Dialog, Panel } from "../../ui";
import { CalibrateArm } from "./CalibrateArm";
import { Calibration } from "./Calibration";
import { Cameras } from "./Cameras";
import { Ports } from "./Ports";
import { Save } from "./Save";
import css from "./Setup.module.css";

const words = text.setup;

/** The setup of the arms, while the agent is in setup mode; otherwise where it is begun. */
export default function Setup({ only }: { only?: Role }) {
  return useStatus((status) => status.mode === "setup", false) ? <Wizard only={only} /> : <Start only={only} />;
}

function Start({ only }: { only?: Role }) {
  const first = useConfig()?.needs_setup === true;
  const why = usePanel(({ link, status }) => beginWhy(link === "open", status, first));
  const [asking, setAsking] = useState(false);
  const [error, setError] = useState("");
  const begin = async () => { setAsking(true); setError(""); setError(await (first ? beginFirstSetup : beginSetup)()); setAsking(false); };
  const [title, about, label] = first ? [words.firstTitle, words.firstText, words.firstGo] : only ? [words.calibrate(only), words.oneText, words.oneGo] : [words.rerunTitle, words.rerunText, words.rerun];
  return (
    <div className={css.page}>
      <Panel title={title}>
        <p>{about}</p>
        {first && <ul className={css.needs}>{words.firstNeeds.map((need) => <li key={need}>{need}</li>)}</ul>}
        <Button variant="primary" busy={asking} why={why || undefined} className={css.start} onClick={() => void begin()}>{label}</Button>
        {error && <p role="alert" className={css.bad}>{error}</p>}
      </Panel>
    </div>
  );
}

const PARTS = { ports: Ports, cameras: Cameras, calibration: Calibration, save: Save };
function Wizard({ only }: { only?: Role }) {
  useReadSetup(only);
  const setup = useSetup();
  const role = useCalibration((calibration) => calibration.role);
  const locked = usePanel(setupLocked);
  const watching = usePanel(({ link, status }) => link === "open" && status?.operator === false);
  const [leaving, setLeaving] = useState(false);
  const { step, error, exit, limp, rerun, leavable } = setup, Part = PARTS[step];
  const there = setup.generation !== null;
  return (
    <div className={css.page}>
      <ol className={css.steps} aria-label={words.stepsLabel}>
        {STEPS.map((one, index) => (
          <li key={one}><button type="button" aria-current={one === step ? "step" : undefined} disabled={limp || exit !== "" || !there} data-done={index < STEPS.indexOf(step) || undefined}
            onClick={() => { void closeCalibration(); void goTo(one); }}>{`${index + 1}. ${words.steps[one]}`}</button></li>))}
      </ol>
      <p className={css.hint}>{words.intro}</p>
      {watching && <p className={css.note}>{words.noControl}</p>}
      {error && <p role="alert" className={css.bad}>{error}</p>}
      {!there ? <p role="status" className={css.hint}>{words.starting}</p> : role ? <CalibrateArm role={role} off={locked} /> : <Part setup={setup} off={locked} />}
      {there && (role ? <CalibrationFoot off={locked} one={rerun && only === role} /> : <Foot off={locked} onLeave={leavable ? () => setLeaving(true) : undefined} />)}
      {leaving && (
        <Dialog title={words.leaveTitle} onClose={() => setLeaving(false)} actions={<><Button onClick={() => setLeaving(false)}>{words.stay}</Button>
          <Button variant="primary" disabled={locked} onClick={() => { setLeaving(false); void leaveSetup(); }}>{words.leaveYes}</Button></>}>
          <p>{rerun ? words.leaveText : words.leaveFirst}</p>
        </Dialog>
      )}
    </div>
  );
}

function Foot({ off, onLeave }: { off: boolean; onLeave?: () => void }) {
  const setup = useSetup();
  const { step, exit } = setup, why = nextWhy(setup), last = step === "save", later = step === "calibration" && needsCalibration(setup) !== null, index = STEPS.indexOf(step);
  return (
    <footer className={css.foot}>
      {index > 0 && <Button icon={ArrowLeft} disabled={exit !== ""} onClick={() => void goTo(STEPS[index - 1]!)}>{words.back}</Button>}
      {onLeave && <Button variant="quiet" disabled={off || busy(setup)} onClick={onLeave}>{words.cancelSetup}</Button>}
      <p id="setup-why" role="status">{why || nextNote(setup)}</p>
      <Button variant={later ? "default" : "primary"} size="l" icon={last ? undefined : ArrowRight} busy={setup.saving} aria-describedby="setup-why"
        disabled={why !== "" || exit !== "" || (last && off)} onClick={({ detail }) => { if (detail < 2) void next(); }}>{later ? words.later : !last ? words.next : setup.saving ? words.saving : words.save}</Button>
    </footer>
  );
}

/** `one`: the setup was begun for this arm alone, so what was calibrated is saved at once. */
function CalibrationFoot({ off, one }: { off: boolean; one: boolean }) {
  const calibration = useCalibration(), files = useSetup(({ files: all }) => all), joints = useRobot()?.joints;
  const reading = useSetup(busy); // the motors, right after the save
  const { busy: working } = calibration, limp = useSetup((setup) => setup.limp), { view, label, why } = calMain(calibration, files, joints ?? []), finish = one && view === "saved";
  return (
    <footer className={css.foot}>
      {view !== "saved" && <Button disabled={working || (off && limp)} onClick={() => void (limp ? cancelCalibration() : closeCalibration())}>{view === "stopped" ? words.calChooseFile : words.cancel}</Button>}
      <p id="setup-why" role="status">{why}</p>
      <Button variant="primary" size="l" busy={working || (finish && reading)} disabled={why !== "" || !joints || (off && (finish || view !== "saved"))} aria-describedby="setup-why"
        onClick={({ detail }) => { if (detail < 2 && joints) void (finish ? saveCalibrated() : calibrateNext(joints)); }}>{finish ? words.finish : label}</Button>
    </footer>
  );
}
