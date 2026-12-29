// An experiment as the agent tells it, for tests.
import type { Experiment, ExperimentStep } from "../state/experiments";

/** In seconds, as the agent writes times. */
export const T = Date.parse("2026-12-28T12:00:00Z") / 1000;
export const step = (n: number, kind: ExperimentStep["kind"], over: Partial<ExperimentStep> = {}): ExperimentStep => ({
  n, kind, state: "done", began_at: T + 60 * n, ended_at: T + 60 * n + 840, episodes: null, made: null, card: null, chat: null, job: null,
  dataset: null, training: null, result: null, why: null, ...over,
});
export const experiment = (over: Partial<Experiment> = {}): Experiment => ({
  id: "e1", goal: "Put the red cube in the tray", by: "Claude", state: "working", scene: { name: "red-cube-tray", scene_id: "s1", gripper_turn: 270 },
  measure: { places: 20, wanted: 16 }, limits: { episodes: 500, trainings: 3, usd: 2, days: 7 }, left: { episodes: 240, trainings: 2, usd: 1.66 },
  created_at: T, started_at: T, ended_at: null, end: null, paused: null, steps: [], notes: [], best: null, paid: 0.34, names: {}, ...over,
});
/** The answer to `/api/evaluations/<id>` of an exam, as far as an experiment reads it. */
export const round = (model: string, areas: Record<string, [number, number]>, [low, high]: [number, number] = [0.5, 0.9]) => ({
  round: { id: "x" },
  report: {
    models: [{ model, worked: 1, total: 2, low, high }],
    areas: { [model]: Object.fromEntries(Object.entries(areas).map(([name, [worked, total]]) => [name, { worked, total }])) },
  },
});
