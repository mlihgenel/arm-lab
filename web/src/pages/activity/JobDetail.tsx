import { RefreshCw, Square } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { cancelJob, isJobActive, loadJobLog, type JobRow } from "../../state/jobs";
import { useSession, useStatus } from "../../state/panel";
import { text } from "../../text/en";
import { Button, Dialog, Progress, StatusDot } from "../../ui";
import css from "./Activity.module.css";
import { datasetHref, jobFraction, jobTone, leftBehindFor, shortDate } from "./jobFormat";
import { Log } from "./Log";

const words = text.activity;
const REC_STATES = ["RECORDING", "RESETTING", "SAVING"];

export function JobDetail({ job }: { job: JobRow }) {
  const { link, operator } = useSession();
  const state = useStatus((s) => s.state, "");
  const recording = REC_STATES.includes(state);
  const active = isJobActive(job);
  const fraction = jobFraction(job);
  const href = datasetHref(job);
  const kindLabel = words.kinds[job.kind] ?? job.kind;
  const stateLabel = words.states[job.state] ?? job.state;
  const leftBehind = leftBehindFor(job);
  const title = `${kindLabel}${job.dataset ? ` · ${job.dataset}` : ""}`;

  const [asking, setAsking] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const [cancelError, setCancelError] = useState("");
  const [copied, setCopied] = useState(false);

  const [log, setLog] = useState<{ busy: boolean; text: string; error: string }>({
    busy: true,
    text: "",
    error: "",
  });
  const logAsk = useRef(0);
  const logShown = useRef(0);

  const runLogFetch = useCallback((id: string) => {
    const mine = ++logAsk.current;
    // An answer that is older than what is shown is dropped. A slow one is not: the list is read
    // again and again, and a log that never answers in between would never be seen.
    const newest = () => mine > logShown.current && Boolean(logShown.current = mine);
    void loadJobLog(id).then(
      (output) => { if (newest()) setLog({ busy: false, text: output || words.noOutput, error: "" }); },
      (error: unknown) => {
        if (newest()) setLog((prev) => ({ ...prev, busy: false, error: words.logFailed((error as Error).message) }));
      },
    );
  }, []);

  const refreshLog = () => {
    setLog((prev) => ({ ...prev, busy: true, error: "" }));
    runLogFetch(job.id);
  };

  // Each reading of the list makes a new object of the job: while it is active its log is read with it.
  const news = active ? job : null;
  useEffect(() => { runLogFetch(job.id); }, [job.id, news, runLogFetch]);

  const cancelWhy = link !== "open" ? text.why.link : !operator ? words.viewer : undefined;

  async function confirmCancel() {
    setAsking(false);
    setCancelling(true);
    setCancelError("");
    try {
      await cancelJob(job.id);
    } catch (error) {
      setCancelError(words.cancelRefused((error as Error).message));
    } finally {
      setCancelling(false);
    }
  }

  async function copyCommit() {
    if (!job.revision) return;
    try {
      await navigator.clipboard.writeText(job.revision);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      /* clipboard unavailable */
    }
  }

  return (
    <article className={css.panel}>
      <header className={css.line}>
        <h2>{title}</h2>
        <StatusDot tone={jobTone(job.state)} label={stateLabel} />
        {active && (
          <span className={css.end}>
            <Button
              variant="danger"
              size="s"
              icon={Square}
              busy={cancelling}
              why={cancelWhy}
              onClick={() => setAsking(true)}
            >
              {words.cancel}
            </Button>
          </span>
        )}
      </header>

      {job.state === "running" && (
        <Progress value={fraction} label={job.phase || stateLabel} />
      )}
      {job.state === "queued" && recording && (
        <p className={css.hint}>{words.afterRecording}</p>
      )}
      {job.sources && job.sources.length > 0 && (
        <p className={css.hint}>{words.from(job.sources)}</p>
      )}
      {job.message && (
        <p className={job.state === "failed" || job.state === "lost" ? css.bad : css.hint} role="status">
          {job.message}
        </p>
      )}
      {leftBehind && (
        <p className={job.state === "lost" ? css.bad : css.warn} role="status">
          {leftBehind}
        </p>
      )}
      {cancelError && (
        <p className={css.bad} role="status">
          {cancelError}
        </p>
      )}

      <div className={css.actions}>
        {href && (
          <a href={href}>{words.openDataset}</a>
        )}
        {job.round && (
          <a href={`#/run/round/${encodeURIComponent(job.round)}`}>{words.openResults}</a>
        )}
        {job.revision && (
          <span className={css.commit}>
            <span>{words.revisionLabel}</span>
            <code className={css.mono}>{job.revision.slice(0, 7)}</code>
            <Button size="s" variant="quiet" onClick={() => void copyCommit()}>
              {copied ? words.copied : words.copy}
            </Button>
          </span>
        )}
      </div>

      <section className={css.section}>
        <h3>{words.details}</h3>
        <dl className={css.facts}>
          <div>
            <dt>{words.facts.kind}</dt>
            <dd>{kindLabel}</dd>
          </div>
          <div>
            <dt>{words.facts.dataset}</dt>
            <dd className={css.mono}>{job.dataset ?? words.none}</dd>
          </div>
          <div>
            <dt>{words.facts.state}</dt>
            <dd>{stateLabel}</dd>
          </div>
          <div>
            <dt>{words.facts.started}</dt>
            <dd>{shortDate(job.created_at) || words.none}</dd>
          </div>
        </dl>
      </section>

      <section className={css.section}>
        <div className={css.line}>
          <h3>{words.logTitle}</h3>
          <span className={css.end}>
            <Button
              size="s"
              variant="quiet"
              icon={RefreshCw}
              busy={log.busy}
              onClick={refreshLog}
            >
              {words.refreshLog}
            </Button>
          </span>
        </div>
        {log.error && (
          <p className={css.bad} role="alert">
            {log.error}
          </p>
        )}
        {log.busy && !log.text && (
          <p className={css.hint} role="status">
            {words.loadingLog}
          </p>
        )}
        {log.text && (
          <Log>{log.text}</Log>
        )}
      </section>

      {asking && active && (
        <Dialog
          title={words.cancelAsk}
          onClose={() => setAsking(false)}
          actions={
            <>
              <Button onClick={() => setAsking(false)}>{words.cancelKeep}</Button>
              <Button
                variant="danger"
                why={cancelWhy}
                onClick={() => void confirmCancel()}
              >
                {words.cancelConfirm}
              </Button>
            </>
          }
        >
          <p><b>{title}</b></p>
          <p>{words.cancelWould[job.kind] ?? words.cancelWouldFallback}</p>
        </Dialog>
      )}
    </article>
  );
}
