import { text } from "../text/en";
import { formatDate } from "./datasetRules";
import { isActive, type Metrics, type ModelNow, type Run } from "./training";

const words = text.training;
export type Tone = "ok" | "warn" | "stop" | "off";
/** `value`: how far, from 0 to 1; null when nobody knows. `bar`: whether it says anything to draw one. */
export interface How { value: number | null; text: string; tone: Tone; bar: boolean }

export function progressOf(run: Run): How {
  const { state, step, steps, output_state } = run;
  const known = step !== null && step > 0 && steps > 0;
  // The model is still being saved after the last step: full only when it is done.
  const value = known ? Math.min(0.99, step / steps) : null;
  const at = (over: Partial<How>): How => ({ value: null, text: words.states[state] ?? state, tone: "off", bar: false, ...over });
  if (state === "submission_unknown") return at({ text: words.notConfirmed, tone: "stop" });
  if (state === "submitting" || state === "scheduling") return at({ text: words.phases[state], bar: true });
  if (state === "running") {
    if (!known) return at({ text: words.phases.preparing, bar: true });
    return at({ value, text: words.step(step, steps), tone: run.loss_broken ? "stop" : run.late ? "warn" : "ok", bar: true });
  }
  if (state === "done") {
    if (output_state === "missing") return at({ value: 1, text: words.noModel, tone: "stop" });
    const ready = output_state === "verified";
    return at({ value: 1, text: ready ? words.phases.ready : words.phases.pending, tone: ready ? "ok" : "off" });
  }
  return at({ value, text: known ? words.step(step, steps) : words.states[state] ?? state, tone: state === "failed" ? "stop" : "off" });
}
/** "2 h 10 min": estimates have no seconds. */
export function roughTime(seconds: number): string {
  const minutes = Math.round(seconds / 60);
  if (minutes < 1) return words.lessThanMinute;
  return minutes < 60 ? `${minutes} min` : `${Math.floor(minutes / 60)} h ${minutes % 60} min`;
}
/** Only the time when it is from today. */
export function recentTime(iso: string): string {
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return words.none;
  const clock = at.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
  return at.toDateString() === new Date().toDateString() ? clock : `${formatDate(iso)}, ${clock}`;
}
export const costOf = (run: Run) => (run.imported || run.max_usd === null ? words.elsewhere : run.cost !== null ? words.spent(run.cost, run.max_usd) : words.atMost(run.max_usd));
export function noteOf(run: Run): string {
  const active = isActive(run);
  return [
    run.elapsed_s === null ? "" : words.elapsed(roughTime(run.elapsed_s), active),
    run.state === "running" && run.left_s !== null ? words.left(roughTime(run.left_s)) : "",
    costOf(run),
    active && run.checked_at ? words.checked(recentTime(run.checked_at)) : "",
  ].filter(Boolean).join(" · ");
}
export const problemOf = (run: Run) => [
  run.loss_broken ? words.broken(run.loss_step) : "", run.late ? words.late(run.minutes) : "", run.message ?? "",
  run.check_error ? words.checkFailed(run.check_error) : "",
].filter(Boolean).join(" ");

export const finished = ({ output_state }: Run) => output_state === "verified";
/** A finished model, or a training that was cut off and can go on from its checkpoint. */
export const isModel = (run: Run) => finished(run) || Boolean(run.checkpoint_step && !isActive(run));
export const originOf = (run: Run) => (!run.parent_model ? words.scratch : `${run.start === "resume" ? words.resumed(run.base_step) : words.finetuned} ${run.parent_model}`);
/** Why a training cannot start from this model now; "" when it can. */
export function lacks(run: Run, now: ModelNow | null, kind: "resume" | "finetune"): string {
  if (now?.id !== run.id) return words.model.checking;
  if (now.error) return words.model.unavailable(now.error);
  if (kind === "resume") return now.checkpoint_step ? "" : words.model.noCheckpoint;
  return finished(run) && now.finished ? "" : words.model.notFinished;
}

// Tried on real histories: three trainings of 20,000 steps, still falling by 16 % at the end, stay quiet.
const [LEVEL_DROP, LEVEL_POINTS, LEVEL_STEPS] = [0.02, 25, 2000]; // the loss of a shorter one says too little
const [DATA_SHARE, DATA_POINTS] = [0.5, 10];
const mean = (values: number[]) => values.reduce((sum, value) => sum + value, 0) / values.length;
export const shareOf = ({ data_s, step_s }: Metrics["more"][number]) => (data_s === null || step_s === null || step_s <= 0 ? null : data_s / step_s);

/** What a rule can tell from the numbers. No rule knows whether the arm will succeed, and none says so. */
export function health(run: Run, metrics: Metrics | undefined): { key: "broken" | "level" | "data" | "steady" | "none"; text: string }[] {
  const say = words.health;
  const wrong = metrics?.points.find(({ loss }) => loss === null)?.step ?? (run.loss_broken ? run.loss_step : null);
  if (wrong !== null) return [{ key: "broken", text: say.broken(wrong) }];
  const losses = (metrics?.points ?? []).map(({ loss }) => loss).filter((loss) => loss !== null);
  if (!metrics || !losses.length) return [{ key: "none", text: isActive(run) ? say.none : say.never }];
  const told: ReturnType<typeof health> = [];
  const fifth = Math.floor(losses.length / 5);
  if (losses.length >= LEVEL_POINTS && metrics.points.at(-1)!.step - metrics.first >= LEVEL_STEPS) {
    const [before, last] = [mean(losses.slice(-2 * fifth, -fifth)), mean(losses.slice(-fifth))];
    if (before - last < LEVEL_DROP * Math.abs(before)) told.push({ key: "level", text: say.level });
  }
  const shares = metrics.more.map(shareOf).filter((share) => share !== null).slice(-DATA_POINTS);
  if (shares.length === DATA_POINTS && mean(shares) > DATA_SHARE) told.push({ key: "data", text: say.data });
  return told.length ? told : [{ key: "steady", text: say.steady }];
}

/** The settings that are not the same in all of these trainings. */
export function differences(runs: Run[]): { label: string; values: string[] }[] {
  const facts = words.facts;
  const rows: [string, (run: Run) => unknown][] = [
    [facts.data, (run) => run.dataset_repo], [facts.revision, (run) => run.revision.slice(0, 7)], [facts.origin, originOf], [facts.steps, (run) => run.steps],
    [facts.batch, (run) => run.batch_size], [facts.gpu, (run) => run.flavor], [facts.minutes, (run) => run.minutes],
  ];
  return rows.map(([label, value]) => ({ label, values: runs.map((run) => String(value(run) ?? words.none)) }))
    .filter(({ values }) => new Set(values).size > 1);
}
/** Seconds since the first number: nobody printed when the first step began. */
export const elapsed = ({ points }: Metrics) => points.map((point) => ({ ...point, x: point.time - points[0]!.time }));
/** The one value of a series that never changes, or null. */
export function steady(values: (number | null)[]): number | null {
  const known = values.filter((value) => value !== null);
  return known.length && known.every((value) => value === known[0]) ? known[0]! : null;
}
