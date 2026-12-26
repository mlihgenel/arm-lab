import type { PanelStatus } from "../api/types.gen";
import { text } from "../text/en";
import { leaderAway } from "./arm";
import { datasetNeedsAttention } from "./datasetRules";
import type { Model } from "./models";
import { appendable, LIMITS, recordingNow, type Dataset, type Goal } from "./recording";
import { isActive, type Run } from "./training";
import { isModel } from "./trainingRules";

/** What Home knows. A list that is null could not be read: nothing is concluded from it. */
export interface Lab {
  status: PanelStatus; problem: { label: string; hint?: string } | null;
  datasets: Dataset[] | null; models: Model[] | null; runs: Run[] | null; goal: Goal | null;
  needsSetup: boolean; uncalibrated: readonly string[];
}
export type SuggestionKey = keyof typeof text.home.suggest;
/** It only opens a page: that page looks again before it does anything. */
export interface Suggestion { key: SuggestionKey; title: string; text: string; go: string; href: string; also?: { label: string; href: string };
  prepare?: { row: Dataset; episodes?: number } } // what a link to Record puts on its form

const words = text.home.suggest;
const at = (page: string, ...parts: string[]) => `#/${[page, ...parts.map(encodeURIComponent)].join("/")}`;
const newestFirst = (rows: Dataset[]) => [...rows].sort((a, b) => (b.created_at ?? "").localeCompare(a.created_at ?? ""));

/** The page of what the arm does now, or null when it waits. */
export function running(status: PanelStatus): { key: "recording" | "model" | "replay" | "teleop"; href: string } | null {
  if (recordingNow(status) || ["RECORDING", "RESETTING", "SAVING"].includes(status.state)) return { key: "recording", href: at("record") };
  if (status.state === "POLICY") {
    const { attempt_trial: trial, model } = status.policy ?? {};
    return { key: "model", href: trial ? at("run", "round", trial.split("/")[0]!) : at("run", ...(model ? [model] : [])) };
  }
  if (status.state === "REPLAY") return { key: "replay", href: at("operate") };
  return status.state === "TELEOP" ? { key: "teleop", href: at("operate") } : null;
}

/** The next step: the first rule that fits. */
export function suggest({ status, problem, datasets, models, runs, goal, needsSetup, uncalibrated }: Lab): Suggestion {
  if (status.mode === "setup") return { key: "setup", ...words.setup, href: "#/setup" };
  if (status.worker_stale) return { key: "stale", ...words.stale, href: at("operate") };
  const now = running(status);
  if (now) return { ...words[now.key], ...now };
  if (["ESTOP", "ERROR"].includes(status.state)) return { key: "stopped", ...words.stopped, href: at("operate") };
  if (problem) return { key: "fix", title: words.fix.title(problem.label), text: problem.hint || words.fix.text, go: words.fix.go, href: at("operate") };

  const real = !status.sim && !status.mock;
  const [bare, more] = status.sim ? [] : uncalibrated;
  if (bare) return { key: "calibrate", title: more ? words.calibrate.both : words.calibrate.title(bare), text: words.calibrate.text, go: words.calibrate.go, href: at("setup", bare) };
  // Without a saved rest pose these arms were hardly used before.
  if (real && status.state === "DISCONNECTED" && !status.rest.available) return { key: "connect", ...words.connect, href: at("operate") };
  const also = needsSetup ? { also: { label: words.setup.title, href: at("setup") } } : {};

  const cut = datasets?.find((row) => row.recording_status === "incomplete" && row.root_kind === "write" && !row.linked);
  if (cut) return { key: "repair", title: words.repair.title(cut.name), text: words.repair.text, go: words.repair.go, href: at("datasets", cut.dataset_id) };
  if (datasets && !datasets.length) return { key: "first", title: status.sim ? words.first.simTitle : words.first.title, text: words.first.text, ...((needsSetup || leaderAway(status)) && words.first.alone), go: words.first.go, href: at("operate"), ...also };

  const open = appendable(datasets ?? [], status);
  const begun = open.find((row) => row.name === goal?.dataset), have = begun?.episodes ?? 0;
  if (begun && goal && have < goal.episodes) {
    const left = goal.episodes - have;
    return {
      key: "more", title: words.more.title(left, begun.name), text: words.more.text(have, goal.episodes), go: words.more.go, href: at("record"),
      prepare: { row: begun, episodes: Math.min(left, LIMITS.episodes[1]) }, also: { label: words.more.also, href: at("datasets", begun.dataset_id) },
    };
  }
  const [newest] = newestFirst((datasets ?? []).filter((row) => row.source !== "mock" && row.episodes && !datasetNeedsAttention(row) && row.recording_status !== "in_progress"));
  // Only the newest: old datasets that were never trained on would hide every later step.
  const uploaded = newest?.revision_status === "local_changes" ? null : newest?.hub_revision; // training reads the uploaded version
  if (newest && runs && !(uploaded && runs.some((run) => run.revision === uploaded && (isActive(run) || isModel(run))))) {
    const key = uploaded ? "train" : "upload";
    return {
      key, title: words[key].title(newest.name), text: words[key].text(newest.episodes!), go: words[key].go, also: { label: words[key].also, href: at("record") },
      href: key === "train" ? at("training", "new", "dataset", newest.dataset_id) : at("datasets", newest.dataset_id),
      ...(open.includes(newest) ? { prepare: { row: newest } } : {}),
    };
  }
  const model = models?.find((row) => row.dataset !== null);
  if (model && !model.problem && !model.tries.length) return { key: "try", title: words.try.title(model.dataset!), text: words.try.text, go: words.try.go, href: at("run", model.id) };
  return { key: "operate", ...words.operate, href: at("operate"), ...also };
}
