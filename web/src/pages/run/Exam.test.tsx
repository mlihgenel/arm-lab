import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test, vi } from "vitest";
import { resetScenes } from "../../state/scenes";
import { resetTraining } from "../../state/training";
import { json } from "../../test/panel";
import { A, agent, B, dock, ID, model, report, resetAgent, round, scene, show, tried } from "../../test/round";

vi.mock("../../stage/loadRenderer", () => ({ loadRenderer: async () => null }));

beforeEach(() => {
  resetAgent();
  resetScenes();
  resetTraining();
});

test("Test in simulation dialog submits POST /api/evaluations/exam and opens Activity", async () => {
  location.hash = "#/run";
  agent.models = [
    model(A, "cube"),
    model(B, "cube2"),
    model("cccccccccccc", "far", { downloaded: false }),
  ];
  const usual = vi.mocked(fetch).getMockImplementation()!;
  vi.mocked(fetch).mockImplementation(async (path, init) => {
    if (path === "/api/scenes") {
      return json({
        scenes: [
          { name: "cube", title: "Cube", task: "Put cube in bin", builtin: true, revision: null, problem: null, modified: null, made_by: null, check: null },
          { name: "desk", title: "My desk", task: "Put block in tray", builtin: false, revision: "r1", problem: null, modified: 1, made_by: null, check: { ok: true, problems: [] } },
        ],
      });
    }
    if (path === "/api/evaluations/exam") {
      agent.sent.push(["evaluations/exam", JSON.parse(String(init?.body))]);
      return json({ ok: true, id: "jobexam00001" }, 202);
    }
    return usual(path, init);
  });

  await show({ state: "IDLE" }); // arm connected -> shows wait note
  await userEvent.click(screen.getByRole("button", { name: "Test in simulation" }));
  const dialog = within(screen.getByRole("dialog"));
  expect(dialog.getByText(/waits while an arm is connected/i)).toBeTruthy();
  expect((dialog.getByRole("checkbox", { name: /^far/ }) as HTMLInputElement).disabled).toBe(true);

  await userEvent.selectOptions(dialog.getByLabelText("Scene"), "desk");
  await userEvent.click(dialog.getByRole("checkbox", { name: /^cube ·/ }));
  await userEvent.clear(dialog.getByLabelText("Places"));
  await userEvent.type(dialog.getByLabelText("Places"), "15");
  await userEvent.click(dialog.getByRole("button", { name: "Start exam" }));

  expect(agent.sent).toEqual([["evaluations/exam", { models: [A], scene: "desk", places: 15 }]]);
  await waitFor(() => expect(location.hash).toBe("#/activity/jobexam00001"));
});

test("an automatic exam round cannot be edited or driven from the dock, and shows areas and delay", async () => {
  agent.kept = round({
    target: "sim",
    by: "exam",
    answer_ms: 100,
    job: "jobexam00001",
    scene,
    closed_at: "2026-12-24T11:00:00",
    models: [A],
    names: { [A]: "cube · 100 steps" },
    plan: [
      { n: 0, model: A, place: 1, seed: 2_000_000_001 },
      { n: 1, model: A, place: 2, seed: 2_000_000_002 },
    ],
    tries: [
      tried(0, false, { why: "grip", auto: true, seed: 2_000_000_001 }),
    ],
  });
  agent.said = report({
    models: [{ model: A, worked: 0, total: 1, low: 0, high: 0.79, median_s: 8.2, why: { grip: 1 } }],
    compare: null,
    few: true,
    left: 1,
    fixed_start: false,
    areas: {
      "back left": { worked: 0, total: 1 },
      "back right": { worked: 0, total: 0 },
      "front left": { worked: 0, total: 0 },
      "front right": { worked: 0, total: 0 },
    },
  });

  await show();
  expect(screen.getAllByText(/Tested automatically/i).length).toBeGreaterThan(0);
  expect(screen.getByText(/100 ms/)).toBeTruthy();
  expect(screen.getAllByText(/Not finished/i).length).toBeGreaterThan(0);
  expect(screen.getByText(/worked out from the simulation/i)).toBeTruthy();
  expect(screen.getByText(/back left/i)).toBeTruthy();
  expect(screen.getByText("Few tries: treat this as a hint.")).toBeTruthy();

  // Cannot edit try squares or end round
  expect(screen.queryByRole("button", { name: "End round" })).toBeNull();
  expect((screen.getByRole("button", { name: /Try 1/ }) as HTMLButtonElement).disabled).toBe(true);
  // Dock has no live-arm controls
  expect(dock().queryByRole("button", { name: /^(Start|Run all|Go to start|Load model)$/ })).toBeNull();
});

test("an open automatic exam hides End round and links to Activity instead of arm controls", async () => {
  agent.kept = round({
    target: "sim",
    by: "exam",
    answer_ms: 100,
    job: "jobexam00009",
    scene,
    closed_at: null,
    models: [A],
    names: { [A]: "cube · 100 steps" },
    plan: [{ n: 0, model: A, place: 1, seed: 2_000_000_001 }],
    tries: [],
  });
  agent.said = report({
    models: [{ model: A, worked: 0, total: 0, low: 0, high: 1, median_s: null, why: {} }],
    compare: null,
    few: true,
    left: 1,
    fixed_start: true,
    areas: null,
  });

  await show();
  expect(screen.queryByRole("button", { name: "End round" })).toBeNull();
  expect(screen.getByText("The object always begins in the same place.")).toBeTruthy();
  expect(dock().queryByRole("button", { name: /^(Start|Run all|Go to start|Load model)$/ })).toBeNull();
  expect(dock().getByRole("link", { name: /Open job/i }).getAttribute("href")).toBe("#/activity/jobexam00009");
});

test("Activity shows an Open results link for a sim_exam job with a round", async () => {
  location.hash = "#/activity/jobexam00042";
  const usual = vi.mocked(fetch).getMockImplementation()!;
  vi.mocked(fetch).mockImplementation(async (path, init) => {
    if (path === "/api/training") return json({ ok: true, runs: [] });
    if (path === "/api/jobs") {
      return json({
        jobs: [
          {
            id: "jobexam00042",
            kind: "sim_exam",
            dataset: null,
            state: "done",
            progress: 1,
            phase: "20 of 20 tries",
            message: "20 of 20 tries",
            round: ID,
            created_at: "2026-12-24T10:00:00",
          },
        ],
      });
    }
    if (path === "/api/jobs/jobexam00042/log") return json({ ok: true, log: "done" });
    return usual(path, init);
  });

  await show();
  expect(await screen.findByRole("heading", { name: "Simulation exam" })).toBeTruthy();
  expect(screen.getByRole("link", { name: "Open results" }).getAttribute("href")).toBe(`#/run/round/${ID}`);
});
