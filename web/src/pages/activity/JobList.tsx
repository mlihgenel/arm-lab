import type { JobRow } from "../../state/jobs";
import { text } from "../../text/en";
import { Progress, StatusDot } from "../../ui";
import css from "./Activity.module.css";
import { groupJobs, jobFraction, jobTone, shortDate } from "./jobFormat";

const words = text.activity;

export function JobList({ jobs, open }: { jobs: JobRow[]; open: string | null }) {
  const groups = groupJobs(jobs);
  return (
    <div className={css.side}>
      {groups.map((group) => (
        <section key={group.key} className={css.group}>
          <h2>{group.title}</h2>
          <ul className={css.list}>
            {group.rows.map((job) => {
              const kindLabel = words.kinds[job.kind] ?? job.kind;
              const stateLabel = words.states[job.state] ?? job.state;
              const fraction = jobFraction(job);
              return (
                <li key={job.id} data-open={job.id === open ? "" : undefined}>
                  <a
                    href={`#/activity/${encodeURIComponent(job.id)}`}
                    className={css.rowLink}
                    aria-current={job.id === open ? "true" : undefined}
                  >
                    <div className={css.line}>
                      <span>{kindLabel}</span>
                      <span className={css.name}>{job.dataset ?? words.none}</span>
                      <span className={css.date}>{shortDate(job.created_at)}</span>
                    </div>
                    <div className={css.line}>
                      <StatusDot tone={jobTone(job.state)} label={stateLabel} />
                      {job.phase && job.state === "running" && (
                        <span className={css.hint}>{job.phase}</span>
                      )}
                    </div>
                    {job.state === "running" && (
                      <Progress value={fraction} label={`${kindLabel} ${job.dataset ?? ""}`.trim()} />
                    )}
                  </a>
                </li>
              );
            })}
          </ul>
        </section>
      ))}
    </div>
  );
}
