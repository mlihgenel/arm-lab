import { useSafeArea } from "../../shell/safeArea";
import { usePhaseClock } from "../../state/clock";
import { usePanel, useStatus } from "../../state/panel";
import { recordingNow } from "../../state/recording";
import { text } from "../../text/en";
import css from "./Record.module.css";

const words = text.record;

function Clock({ phase }: { phase: string }) {
  const area = useSafeArea();
  const length = useStatus((status) => status.job.duration_s ?? null, null);
  const elapsed = usePhaseClock();
  const open = usePanel(({ link }) => link === "open");
  const left = length === null ? 0 : Math.max(0, length - elapsed);
  if (phase === "countdown") {
    return <p className={css.countdown} style={{ right: area.right }} aria-label={words.phases.countdown}><span>{Math.max(1, Math.ceil(left - 1e-6))}</span></p>;
  }
  return <>
    <span className={css.line} aria-hidden><span style={{ width: `${length ? Math.min(100, (100 * elapsed) / length) : 0}%` }} /></span>
    <p className={css.time} style={{ right: area.right, top: area.top + 16 }}>{phase === "recording" && open && <span aria-hidden />}{words.time(elapsed, length)}{!open && ` · ${words.lastKnown}`}</p>
  </>;
}

/** Large enough to be read from the arm: the countdown, then the running time of an episode or a model. */
export function RecordOverlay() {
  const phase = useStatus((status) => (recordingNow(status) || status.state === "POLICY" ? status.job.phase ?? "" : ""), "");
  return ["countdown", "recording", "running"].includes(phase) ? <Clock key={phase} phase={phase} /> : null;
}
