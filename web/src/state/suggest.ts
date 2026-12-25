import type { PanelStatus } from "../api/types.gen";
import { text } from "../text/en";
import { datasetNeedsAttention } from "./datasetRules";
import type { Model } from "./models";
import { appendable, recordingNow, type Dataset, type RecordForm } from "./recording";
import { isActive, type Run } from "./training";
import { isModel } from "./trainingRules";

/** What Home knows. A list that is null could not be read: nothing is concluded from it. */
export interface Lab {
  status: PanelStatus; problem: { label: string; hint?: string } | null;
  datasets: Dataset[] | null; models: Model[] | null; runs: Run[] | null; form: Pick<RecordForm, "dataset" | "episodes">;
}
export type SuggestionKey = keyof typeof text.home.suggest;
/** It only opens a page: that page looks again before it does anything. */
export interface Suggestion { key: SuggestionKey; title: string; text: string; go: string; href: string; also?: { label: string; href: string } }

const words = text.home.suggest;
const at = (page: string, ...parts: string[]) => `#/${[page, ...parts.map(encodeURIComponent)].join("/")}`;
const newestFirst = (rows: Dataset[]) => [...rows].sort((a, b) => (b.created_at ?? "").localeCompare(a.created_at ?? ""));

/** The page of what the arm does now, or null when it waits. */
export function running(status: PanelStatus): { key: "recording" | "model" | "replay" | "teleop"; href: string } | null {
  if (recordingNow(status) || ["RECORDING", "RESETTING", "SAVING"].includes(status.state)) return { key: "recording", href: at("record") };
  if (status.state === "POLICY") return { key: "model", href: at("run") };
  if (status.state === "REPLAY") return { key: "replay", href: at("operate") };
  return status.state === "TELEOP" ? { key: "teleop", href: at("operate") } : null;
}

/** The next step: the first rule that fits. */
export function suggest({ status, problem, datasets, models, runs, form }: Lab): Suggestion {
  if (status.mode === "setup") return { key: "setup", ...words.setup, href: "/#/setup" };
  const now = running(status);
  if (now) return { ...words[now.key], ...now };
  if (["ESTOP", "ERROR"].includes(status.state)) return { key: "stopped", ...words.stopped, href: at("operate") };
  if (problem) return { key: "fix", title: words.fix.title(problem.label), text: problem.hint || words.fix.text, go: words.fix.go, href: at("operate") };

  const cut = datasets?.find((row) => row.recording_status === "incomplete" && row.root_kind === "write" && !row.linked);
  if (cut) return { key: "repair", title: words.repair.title(cut.name), text: words.repair.text, go: words.repair.go, href: at("datasets", cut.dataset_id) };
  if (datasets && !datasets.length) return { key: "first", title: status.sim ? words.first.simTitle : words.first.title, text: words.first.text, go: words.first.go, href: at("operate") };

  const begun = appendable(datasets ?? [], status.sim).find((row) => row.name === form.dataset), have = begun?.episodes ?? 0;
  if (begun && form.episodes !== null && have < form.episodes) {
    return { key: "more", title: words.more.title(form.episodes - have, begun.name), text: words.more.text(have, form.episodes), go: words.more.go, href: at("record") };
  }
  const [newest] = newestFirst((datasets ?? []).filter((row) => row.source !== "mock" && row.episodes && !datasetNeedsAttention(row) && row.recording_status !== "in_progress"));
  if (newest && runs && !runs.some((run) => run.dataset === newest.name && (isActive(run) || isModel(run)))) {
    const key = newest.hub_revision ? "train" : "upload";
    return {
      key, title: words[key].title(newest.name), text: words[key].text(newest.episodes!), go: words[key].go, also: { label: words[key].also, href: at("record") },
      href: key === "train" ? at("training", "new", "dataset", newest.dataset_id) : at("datasets", newest.dataset_id),
    };
  }
  const model = models?.find((row) => row.dataset !== null);
  if (model && !model.problem && !model.tries.length) return { key: "try", title: words.try.title(model.dataset!), text: words.try.text, go: words.try.go, href: at("run", model.id) };
  return { key: "operate", ...words.operate, href: at("operate") };
}
