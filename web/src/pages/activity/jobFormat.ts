import { isJobActive, type JobRow } from "../../state/jobs";
import { text } from "../../text/en";
import type { Tone } from "../../ui";

const NEW_ID_KINDS = ["delete_episodes", "merge_datasets", "sim_generate"];

export function jobTone(state: string): Tone {
  if (state === "done") return "ok";
  if (state === "running" || state === "queued") return "warn";
  if (state === "failed" || state === "lost") return "stop";
  return "off";
}

export function jobFraction(job: JobRow): number | null {
  if (job.state !== "running" || job.progress === null || !Number.isFinite(job.progress)) {
    return null;
  }
  return Math.min(99, Math.max(0, Math.floor(100 * job.progress))) / 100;
}

export function datasetHref(job: JobRow): string | null {
  if (isJobActive(job)) return null;
  if (NEW_ID_KINDS.includes(job.kind) && job.state === "done" && job.dataset) {
    return `#/datasets/${encodeURIComponent(job.dataset)}`;
  }
  if (job.dataset_id) return `#/datasets/id:${encodeURIComponent(job.dataset_id)}`;
  return null;
}

/** What a job that was cancelled or crashed left; null for another one. */
export function leftBehindFor({ kind, state }: JobRow): string | null {
  if (state !== "cancelled" && state !== "lost") return null;
  return (state === "lost" ? text.activity.crashed[kind] : null) ?? text.activity.leftBehind[kind] ?? text.activity.leftBehindFallback;
}

export function shortDate(iso: string | null | undefined): string {
  if (!iso) return "";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
}

export function groupJobs(jobs: JobRow[]): { key: string; title: string; rows: JobRow[] }[] {
  const buckets: Record<"running" | "queued" | "finished", JobRow[]> = {
    running: [],
    queued: [],
    finished: [],
  };
  for (const job of jobs) {
    if (job.state === "running") buckets.running.push(job);
    else if (job.state === "queued") buckets.queued.push(job);
    else buckets.finished.push(job);
  }
  return (["running", "queued", "finished"] as const)
    .map((key) => ({ key, title: text.activity.groups[key] ?? key, rows: buckets[key] }))
    .filter((group) => group.rows.length > 0);
}
