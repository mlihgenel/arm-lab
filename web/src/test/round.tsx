// Helpers for tests: an evaluation round as the agent answers it.
import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import { App } from "../App";
import { live } from "../api/live";
import { resetConfig } from "../state/config";
import { resetJobs } from "../state/jobs";
import { resetModels } from "../state/models";
import { usePanel } from "../state/panel";
import { resetRounds, type Report, type Round, type Try } from "../state/rounds";
import { ack, front, json, resetPanel, robot, screenWidth, status } from "./panel";

export const A = "aaaaaaaaaaaa", B = "bbbbbbbbbbbb", ID = "0123456789ab";
export function round(over: Partial<Round> = {}): Round {
  return {
    id: ID, title: "Which is better", target: "real", created_at: "2026-12-24T10:00:00", closed_at: null, seconds: 20, look_every_s: 1.5,
    blind: false, scene: null, models: [A, B], names: { [A]: "pencil · 100 steps", [B]: "pencil · 200 steps" }, places: [1, 2],
    plan: [{ n: 0, model: B, place: 2, seed: null }, { n: 1, model: A, place: 2, seed: null }, { n: 2, model: A, place: 1, seed: null }, { n: 3, model: B, place: 1, seed: null }],
    tries: [], ...over,
  };
}
export const scene = { name: "cube", scene_id: "s1", gripper_turn: 0 };
export const simRound = (over: Partial<Round> = {}) => {
  const made = round({ target: "sim", scene, ...over });
  return { ...made, plan: made.plan.map((item) => ({ ...item, seed: item.place * 10 })) };
};
export const tried = (n: number, worked: boolean | null, over: Partial<Try> = {}): Try => ({
  n, attempt: `t${n}`, worked, why: null, note: null, seconds: 20, end: "time", seed: null, auto: false, at: "2026-12-24T10:05:00", ...over,
});
export function report(over: Partial<Report> = {}): Report {
  const row = (model: string, worked: number, total: number) => ({ model, worked, total, low: 0.481, high: 0.855, median_s: 12.4, why: { grip: total - worked } });
  return { models: [row(A, 14, 20), row(B, 18, 20)], compare: { better: [1, 2, 3, 4, 5, 6], worse: [7], same: 13, other_place: 0, p: 0.125 }, few: false, left: 0, ...over };
}

type Model = ReturnType<typeof model>;
export const model = (id: string, dataset: string, more: object = {}) => ({ id, dataset, steps: 100, finished_at: null, downloaded: true, problem: null, calibration_known: true, job: null, tries: [], ...more });
/** What the fake agent has, and what was asked of it. */
export const agent = { sent: [] as [string, Record<string, unknown>][], kept: round(), said: report(), refuse: {} as Record<string, string>, models: [] as Model[] };
export const types = () => agent.sent.map(([type]) => type);

export function resetAgent() {
  localStorage.clear();
  screenWidth(1366);
  location.hash = `#/run/round/${ID}`;
  Object.assign(agent, { sent: [], kept: round(), said: report({ few: true, left: 4 }), refuse: {}, models: [model(A, "pencil"), model(B, "cube")] });
  resetConfig(); resetJobs(); resetModels(); resetRounds();
  vi.spyOn(live, "camera").mockReturnValue(() => {});
  vi.spyOn(live, "joints").mockReturnValue(() => {});
  vi.stubGlobal("fetch", vi.fn(async (path: string, init?: RequestInit) => {
    const body = init?.body ? JSON.parse(String(init.body)) : {};
    if (path === "/api/robot") return json(robot);
    if (path === "/api/scenes") return json({ scenes: [] });
    if (path === "/api/config") return json({ generation: 1, mode: "run", cameras: {}, loop: { record_hz: 30 } });
    if (path === "/api/datasets") return json({ datasets: [] });
    if (path === "/api/jobs") return json({ jobs: [] });
    if (path === "/api/experiments") return json({ experiments: [], unreadable: [] });
    if (path === "/api/assistant/keys") return json({ keys: [] });
    if (path.startsWith("/api/scene3d/")) return json({ scene: path.split("/").at(-1), statics: [], bodies: [] });
    if (path === "/api/models") return json({ ok: true, models: agent.models });
    if (path === "/api/evaluations" && init?.method !== "POST") return json({ ok: true, broken: ["bad.json"], rounds: [{ id: ID, title: agent.kept.title, target: agent.kept.target, created_at: agent.kept.created_at, closed_at: null, models: 2, done: agent.kept.tries.length, total: 4 }] });
    if (path === `/api/evaluations/${ID}`) return json({ ok: true, round: agent.kept, report: agent.said });
    const name = path === "/api/cmd" ? body.type : path.replace(/^\/api\//, "").replace(ID, "ID");
    agent.sent.push([name, path === "/api/cmd" ? body.args : body]);
    if (agent.refuse[name]) return json({ ok: false, error: agent.refuse[name] }, 409);
    if (path === `/api/evaluations/${ID}/try`) {
      agent.kept = { ...agent.kept, tries: [...agent.kept.tries.filter(({ attempt }) => attempt !== body.attempt), tried(body.n, body.worked, { attempt: body.attempt, why: body.why ?? null, note: body.note ?? null, auto: Boolean(body.auto) })] };
      return json({ ok: true, round: agent.kept, report: agent.said });
    }
    if (path === `/api/evaluations/${ID}/close`) { agent.kept = { ...agent.kept, closed_at: "2026-12-24T11:00:00" }; return json({ ok: true, round: agent.kept, report: agent.said }); }
    if (path === "/api/evaluations") return json({ ok: true, round: agent.kept, report: agent.said }, 201);
    return path === "/api/cmd" || path === "/api/stop" ? ack(name) : json({ ok: true });
  }));
}
export const policy = (id: string, more: object = {}) => ({ model: id, name: "secret-name", state: "ready", at_start: false, start_problem: null, attempt: null, attempt_end: null, attempt_s: null, attempt_trial: null, attempt_seed: null, message: null, device: "mps", answer_ms: 42, ...more });
export const ended = (id: string, n: number, more: object = {}) => policy(id, { attempt: `t${n}`, attempt_end: "time", attempt_s: 20, attempt_trial: `${ID}/${n}`, ...more });
let base: object = {};
export async function show(over: object = {}) {
  base = agent.kept.target === "sim" ? { cameras: front, sim: true, sim_scene: "cube", sim_scene_id: "s1", sim_gripper_turn: 0, sim_seed: null, sim_success: false } : { cameras: front, sim_seed: null };
  resetPanel({ ...base, ...over });
  render(<App />);
  await act(async () => {});
  await act(async () => {});
}
export const become = (over: object) => act(async () => usePanel.setState({ link: "open", status: status({ ...base, ...over }) }));
export const wait = (ms = 850) => act(() => new Promise((done) => setTimeout(done, ms)));
export const dock = () => within(screen.getByRole("group", { name: "Controls" }));
export const press = async (name: string) => { await userEvent.click(dock().getByRole("button", { name })); };
export const yes = () => userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Yes, move the arm" }));
