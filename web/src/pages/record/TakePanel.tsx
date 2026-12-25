import { usePanel } from "../../state/panel";
import { recordingNow, troubled, useRecording, type Take } from "../../state/recording";
import { useRobot } from "../../state/robot";
import { text } from "../../text/en";
import { Panel, Progress } from "../../ui";
import css from "./Record.module.css";
import { Review } from "./Review";
import { SoundSwitch } from "./SetupPanel";

const words = text.record;
const STRIP_MOST = 60;

function EpisodeStrip({ total, saved, now, takes }: { total: number; saved: number; now: number; takes: Record<number, Take> }) {
  if (total > STRIP_MOST) return <Progress label={words.saved(saved, total)} value={saved / total} />;
  return (
    <ul aria-label={words.strip} className={css.strip}>
      {Array.from({ length: total }, (_, index) => {
        const state = index < saved ? (takes[index] && troubled(takes[index]) ? "problem" : "saved") : index === now ? "now" : "open";
        return <li key={index} data-state={state} title={words.stripItem(index + 1, state)} aria-label={words.stripItem(index + 1, state)}>{index + 1}</li>;
      })}
    </ul>
  );
}

/** How the newest episode went. `waits`: it is not saved yet, and is the `number`th of this recording. */
function TakeFacts({ take, waits = false, number = 0 }: { take: Take; waits?: boolean; number?: number }) {
  const robot = useRobot();
  const titles = new Map(robot?.joints.map(({ name, title }) => [`${name}.pos`, title]));
  const still = (take.still_joints ?? []).map((joint) => titles.get(joint) ?? joint);
  return (
    <div className={css.last} data-problem={troubled(take) || undefined}>
      <strong>{waits ? words.review.title(number) : words.last(take.index + 1)}</strong>
      <span>{words.lastFacts(take.frames, take.wall_s)}</span>
      {take.success != null && <span>{take.success ? words.success : words.noSuccess}</span>}
      {!take.timing_ok && <span className={css.warn}>{(take.realtime_factor ?? 1) < 0.95 ? words.slow : take.dup_frames ? words.repeated(take.dup_frames, take.frames) : words.timing}</span>}
      {still.length > 0 && <span className={css.warn}>{words.still(still)}</span>}
    </div>
  );
}

/** The running recording: which episode, how the last one went, what the agent says. */
export function TakePanel() {
  const status = usePanel((panel) => panel.status);
  const takes = useRecording((recording) => recording.takes);
  const open = usePanel(({ link }) => link === "open");
  if (!status || !recordingNow(status)) return null;
  const { job } = status;
  const last = job.last_episode;
  return (
    <Panel title={job.dataset!} tone="glass" actions={<SoundSwitch />}>
      <p className={css.task}>{job.task}</p>
      <EpisodeStrip total={job.episodes_total ?? 0} saved={job.episodes_saved ?? 0} now={job.episode ?? 0} takes={last ? { ...takes, [last.index]: last } : takes} />
      {open && job.phase === "recording" && job.frame != null && <p className={css.fact}>{words.frames(job.frame)}</p>}
      {job.phase === "recording" && job.cube_in_bin != null && <p role="status" className={css.fact}>{job.cube_in_bin ? words.success : words.noSuccess}</p>}
      {job.phase === "review" && job.take
        ? <><Review key={job.phase_token} token={job.phase_token ?? ""} number={(job.episode ?? 0) + 1} /><TakeFacts take={job.take} waits number={(job.episode ?? 0) + 1} /></>
        : last && <TakeFacts take={last} />}
      {Boolean(job.redone) && <p className={css.fact}>{words.redone(job.redone!)}</p>}
      {Boolean(job.failed_takes) && <p className={css.fact}>{words.failed(job.failed_takes!)}</p>}
      <p className={css.fact}>{job.phase === "review" ? words.review.keys : words.keys}</p>
    </Panel>
  );
}
