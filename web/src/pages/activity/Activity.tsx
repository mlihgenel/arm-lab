import { useEffect, useState } from "react";
import { go } from "../../routes";
import { activeJobCount, loadJobs, useJobs, useWatchJobs } from "../../state/jobs";
import { useSession } from "../../state/panel";
import { isActive, loadKnownTraining, useTraining } from "../../state/training";
import { text } from "../../text/en";
import { Button, EmptyState, Segmented } from "../../ui";
import css from "./Activity.module.css";
import { AssistantCalls } from "./AssistantCalls";
import { HistoryView } from "./HistoryView";
import { JobDetail } from "./JobDetail";
import { JobList } from "./JobList";

const words = text.activity;

/** `#/activity`, `#/activity/<job_id>` and `#/activity/history`. */
export default function Activity({ parts: [first = ""] }: { parts: string[] }) {
  useWatchJobs(true);
  const { link, operator } = useSession();
  const { jobs, jobsLoaded, jobsError } = useJobs();
  const runs = useTraining((state) => state.runs);

  // Read cached local training list (no Hugging Face request) so active paid trainings link out.
  useEffect(() => {
    if (link !== "open") return;
    void loadKnownTraining();
  }, [link]);

  const inHistory = first === "history";
  const inAssistant = first === "assistant";
  const selectedId = !inAssistant && !inHistory && first ? first : null;
  // Without an address the newest job is shown, and stays: another one may begin while this one is read.
  const [kept, setKept] = useState<string | null>(null);
  const shown = jobs.find((j) => j.id === (selectedId ?? kept)) ?? null;
  const selected = shown ?? (selectedId ? null : jobs[0] ?? null);
  if (!selectedId && selected && selected.id !== kept) setKept(selected.id);
  const activeRuns = runs.filter(isActive);
  const runningJobs = activeJobCount(jobs);

  return (
    <div className={css.page}>
      <div className={css.bar}>
        <Segmented
          label={words.view}
          value={inAssistant ? "assistant" : inHistory ? "history" : "jobs"}
          onChange={(next) => go(next === "jobs" ? "activity" : `activity/${next}`)}
          options={[
            { value: "jobs", label: words.views.jobs },
            { value: "history", label: words.views.history },
            { value: "assistant", label: words.views.assistant },
          ]}
        />
      </div>

      {activeRuns.length > 0 && (
        <div className={css.strip} role="status">
          <span>{words.trainingsActive(activeRuns.length)}</span>
          <span className={css.stripLinks}>
            {activeRuns.map((run) => (
              <a key={run.id} href={`#/training/run/${encodeURIComponent(run.id)}`}>
                {run.dataset}
              </a>
            ))}
            <a href="#/training">{words.openTraining} →</a>
          </span>
        </div>
      )}

      {inAssistant ? <AssistantCalls /> : inHistory ? (
        <HistoryView />
      ) : (
        <>
          {jobsError && (
            <p className={css.error} role="status">
              <span>
                {words.error}
                {jobs.length > 0 && ` ${words.oldList}`}
              </span>
              <Button size="s" onClick={() => void loadJobs()}>
                {words.tryAgain}
              </Button>
            </p>
          )}
          {!operator && runningJobs > 0 && (
            <p className={css.hint} role="status">
              {words.viewer}
            </p>
          )}
          {!jobs.length && !jobsError && (
            jobsLoaded ? (
              <EmptyState title={words.emptyTitle} text={words.empty} />
            ) : (
              <p className={css.hint} role="status">
                {words.loading}
              </p>
            )
          )}
          {jobs.length > 0 && (
            <div className={css.grid} data-chosen={selectedId ? "" : undefined}>
              <JobList jobs={jobs} open={selected?.id ?? null} />
              {selected ? (
                <JobDetail key={selected.id} job={selected} />
              ) : (
                <p className={css.empty}>
                  {selectedId ? (jobsLoaded ? words.gone : words.loading) : words.pick}
                </p>
              )}
            </div>
          )}
          {!jobs.length && jobsLoaded && selectedId && (
            <p className={css.hint}>{words.gone}</p>
          )}
        </>
      )}
    </div>
  );
}
