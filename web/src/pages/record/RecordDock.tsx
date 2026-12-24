import { useCallback, useEffect, useState } from "react";
import { command, refusal, useRefusal } from "../../state/arm";
import { useConfig } from "../../state/config";
import { usePanel, useStatus } from "../../state/panel";
import { formProblems, mayGoOn, recordCommand, recordingNow, setForm, startRecording, useForm, useRecording } from "../../state/recording";
import { text } from "../../text/en";
import { Button, Dialog } from "../../ui";
import { Actions, MainButton } from "../operate/Dock";
import css from "../operate/Operate.module.css";
import { useRecordKeys } from "./useRecordKeys";

const words = text.record;
const TICK_MS = 100;

/** A question about what runs now. It goes when that is over. */
function Ask({ kind, onClose }: { kind: "redo" | "finish"; onClose: () => void }) {
  const job = useStatus((status) => status.job, null);
  const type = kind === "redo" ? "record_rerecord" as const : "record_stop" as const;
  const refused = useRefusal(type);
  const recording = job?.phase === "recording";
  const over = Boolean(refused) || Boolean(job?.stop_requested) || (kind === "redo" && !recording);
  useEffect(() => { if (over) onClose(); }, [over, onClose]);
  const short = recording && (job?.frame ?? 0) < (job?.min_frames_to_save ?? 0);
  const dropped = recording && typeof job?.failed_takes === "number" && job.cube_in_bin === false;
  const { title, yes } = words.ask[kind];
  const what = kind === "redo" ? words.ask.redo.text : short ? words.ask.finish.short : dropped ? words.ask.finish.dropped : recording ? words.ask.finish.running : words.ask.finish.text;
  return (
    <Dialog title={title} onClose={onClose} actions={<>
      <Button onClick={onClose}>{words.ask.cancel}</Button>
      <Button variant="primary" onClick={() => { onClose(); void recordCommand(type); }}>{yes}</Button></>}>{what}</Dialog>
  );
}

/** Buttons and keys of a running recording. */
function Session({ settled }: { settled: boolean }) {
  const phase = useStatus((status) => status.job.phase ?? "", "");
  const number = useStatus((status) => (status.job.episode ?? 0) + 1, 1);
  const total = useStatus((status) => status.job.episodes_total ?? 0, 0);
  const queued = useStatus((status) => Boolean(status.job.next_queued), false);
  const stopping = useStatus((status) => Boolean(status.job.stop_requested), false);
  const goesOn = useStatus(mayGoOn, false);
  const refused = useRefusal("record_next");
  const [asked, ask] = useState<"redo" | "finish" | null>(null);
  const close = useCallback(() => ask(null), []);
  const redo = phase === "recording" && !refused;
  const finish = !refused && !stopping && phase !== "finalizing";
  const sim = useStatus((status) => status.sim, false);
  useRecordKeys({ next: () => { if (goesOn && !refused) void recordCommand("record_next"); }, redo: () => { if (redo) ask("redo"); }, finish: () => { if (finish) ask("finish"); } });
  return <>
    <p className={css.doing} role="status"><strong>{words.episode(number, total)}</strong><span>{refused ?? (stopping ? words.stopping : words.phases[phase] ?? phase)}</span></p>
    {phase === "recording" && <Button size="l" disabled={!redo} onClick={() => ask("redo")}>{words.redo}</Button>}
    {sim && phase === "ready" && <Button size="l" disabled={Boolean(refused)} onClick={() => void command("sim_reset")}>{text.sim.reset}</Button>}
    <Button size="l" disabled={!finish} onClick={() => ask("finish")}>{words.finish}</Button>
    <MainButton settled={settled} action={{ type: "record_next", label: queued ? words.queued : words.next[phase]?.(number) ?? words.nextOther, off: !goesOn, tucked: true, run: () => recordCommand("record_next") }} />
    {asked && <Ask kind={asked} onClose={close} />}
  </>;
}

/** Counts one episode's length while teleop runs. Nothing is written. */
function useRehearsal() {
  const [length, setLength] = useState<number | null>(null);
  const [shown, setShown] = useState(0);
  const following = useStatus((status) => status.state === "TELEOP" && status.job.phase === "follow", false);
  const running = length !== null && following && shown < length;
  useEffect(() => {
    if (!running) return;
    const from = performance.now() - shown * 1000;
    const timer = setInterval(() => setShown(Math.min(length, (performance.now() - from) / 1000)), TICK_MS);
    return () => clearInterval(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `shown` is where it starts, not a reason to start again
  }, [running, length]);
  return { length, shown, following, start: (seconds: number) => { setShown(0); setLength(seconds); }, end: () => setLength(null) };
}
const longer = (seconds: number) => Math.min(600, Math.ceil((seconds * 1.25) / 5) * 5);

function Before({ settled }: { settled: boolean }) {
  const status = usePanel((panel) => panel.status);
  const link = usePanel((panel) => panel.link);
  const config = useConfig();
  const form = useForm();
  const datasets = useRecording((recording) => recording.datasets);
  const rehearsal = useRehearsal();
  if (!status || !["IDLE", "TELEOP"].includes(status.state)) return <Actions settled={settled} />;
  const problems = Object.keys(formProblems(form, datasets));
  const wrong = problems.length === 1 && !form.task ? words.noTask : problems.length ? words.fields : undefined;
  const why = config?.recording_unavailable || refusal("record_start", { link, status }) || wrong;
  const noTeleop = refusal("teleop_start", { link, status });
  const { length, shown, following } = rehearsal;
  const done = length !== null && shown >= length;
  async function rehearse() {
    if (status!.sim) await command("sim_reset");
    if (await command("teleop_start")) rehearsal.start(form.episode_s ?? 20);
  }
  return <>
    <div className={css.doing} role="status">
      <strong>{length === null || !following ? text.operate.states[status.state] : done ? words.enough(length) : words.rehearsal(shown, length)}</strong>
      {why ? <span>{why}</span> : status.state === "TELEOP" && length === null ? <span>{words.fromTeleop}</span> : status.state === "TELEOP" && length !== null && !done && <span>{words.rehearsalNote}</span>}
    </div>
    {status.state === "IDLE" && !noTeleop && <Button size="l" onClick={() => void rehearse()}>{words.rehearse}</Button>}
    {done && following && <>
      <Button size="l" onClick={() => { setForm({ episode_s: longer(length) }); rehearsal.end(); }}>{words.make(longer(length))}</Button>
      <Button size="l" onClick={rehearsal.end}>{words.fine}</Button></>}
    <MainButton settled={settled} action={{ type: "record_start", label: words.start, off: Boolean(why), tucked: true, run: () => startRecording(status.sim) }} />
  </>;
}

export function RecordDock({ settled }: { settled: boolean }) {
  return useStatus(recordingNow, false) ? <Session settled={settled} /> : <Before settled={settled} />;
}
