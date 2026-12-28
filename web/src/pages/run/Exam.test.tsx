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

test("Test in simulation dialog uses 'test' wording, submits POST /api/evaluations/exam and opens Activity", async () => {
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
    if (path === "/api/evaluations" && init?.method !== "POST") {
      return json({
        ok: true,
        broken: [],
        rounds: [
          {
            id: ID,
            title: "cube · test",
            target: "sim",
            by: "exam",
            created_at: "2026-12-24T10:15:00",
            closed_at: "2026-12-24T10:20:00",
            models: 2,
            model_names: ["cube · 100 steps", "cube2 · 200 steps"],
            done: 4,
            total: 4,
          },
        ],
      });
    }
    if (path === "/api/evaluations/exam") {
      agent.sent.push(["evaluations/exam", JSON.parse(String(init?.body))]);
      return json({ ok: true, id: "jobexam00001" }, 202);
    }
    return usual(path, init);
  });

  await show({ state: "IDLE" });
  // Item 13: round list shows date and model names to distinguish tests of the same scene.
  const rowLink = screen.getByRole("link", { name: /cube · test/ });
  expect(rowLink.textContent).toContain("cube · 100 steps");
  expect(rowLink.textContent).toContain("cube2 · 200 steps");
  expect(rowLink.textContent).toMatch(/24 Dec|10:15/);

  await userEvent.click(screen.getByRole("button", { name: "Test in simulation" }));
  const dialog = within(screen.getByRole("dialog"));
  expect(dialog.getByText(/waits while an arm is connected/i)).toBeTruthy();
  expect(dialog.queryByText(/exam/i)).toBeNull();
  expect((dialog.getByRole("checkbox", { name: /^far/ }) as HTMLInputElement).disabled).toBe(true);

  await userEvent.selectOptions(dialog.getByLabelText("Scene"), "desk");
  await userEvent.click(dialog.getByRole("checkbox", { name: /^cube ·/ }));
  await userEvent.clear(dialog.getByLabelText("Places"));
  await userEvent.type(dialog.getByLabelText("Places"), "15");
  await userEvent.click(dialog.getByRole("button", { name: "Start test" }));

  expect(agent.sent).toEqual([["evaluations/exam", { models: [A], scene: "desk", places: 15 }]]);
  await waitFor(() => expect(location.hash).toBe("#/activity/jobexam00001"));
});

test("unfinished two-model test hides verdict and median duration, shows side-by-side areas and training seed notes", async () => {
  agent.kept = round({
    target: "sim",
    by: "exam",
    answer_ms: 100,
    job: "jobexam00001",
    scene,
    closed_at: "2026-12-24T11:00:00",
    models: [A, B],
    names: { [A]: "cube · 100 steps", [B]: "cube2 · 200 steps" },
    training_exam_seeds: { [A]: 3, [B]: null },
    plan: [
      { n: 0, model: A, place: 1, seed: 2_000_000_001 },
      { n: 1, model: B, place: 1, seed: 2_000_000_001 },
      { n: 2, model: A, place: 2, seed: 2_000_000_002 },
      { n: 3, model: B, place: 2, seed: 2_000_000_002 },
    ],
    tries: [
      tried(0, true, { auto: true, seed: 2_000_000_001 }),
      tried(1, false, { why: "grip", auto: true, seed: 2_000_000_001 }),
    ],
  });
  agent.said = report({
    models: [
      { model: A, worked: 20, total: 22, low: 0.72, high: 0.98, median_s: 8.2, why: {} },
      { model: B, worked: 5, total: 22, low: 0.09, high: 0.43, median_s: 8.2, why: { grip: 17 }, unseen: { worked: 1, total: 4 } },
    ],
    compare: { better: [], worse: [1, 2, 3, 4, 5, 6, 7, 8, 9, 10], same: 12, other_place: 0, p: 0.002 },
    few: false,
    left: 6, // unfinished!
    fixed_start: false,
    areas: {
      [A]: {
        "back left": { worked: 4, total: 5 },
        "back right": { worked: 5, total: 5 },
        "front left": { worked: 5, total: 6 },
        "front right": { worked: 6, total: 6 },
      },
      [B]: {
        "back left": { worked: 0, total: 5 },
        "back right": { worked: 2, total: 5 },
        "front left": { worked: 1, total: 6 },
        "front right": { worked: 2, total: 6 },
      },
    },
  });

  await show();
  expect(screen.getAllByText(/Tested automatically/i).length).toBeGreaterThan(0);
  expect(screen.getByText(/100 ms/)).toBeTruthy();
  expect(screen.getAllByText(/Not finished/i).length).toBeGreaterThan(0);
  expect(screen.getByText(/worked out from the simulation/i)).toBeTruthy();

  // Item 11: median duration sentence must NOT appear on automatic simulation tests.
  expect(screen.queryByText(/Half of the tries took less than/i)).toBeNull();

  // Only the model whose first pictures were looked at says how often the object was missing.
  expect(screen.getAllByText(/first picture/i).map((line) => line.textContent)).toEqual([
    "The object was not in the first picture in 4 of 22 tries; 1 of those worked.",
  ]);

  // Item 6: unfinished automatic test must NOT render comparison verdict / p-value!
  expect(screen.queryByText(/did better at/i)).toBeNull();
  expect(screen.queryByText(/chance/i)).toBeNull();

  // Item 3: per-model areas table renders side-by-side counts for both models.
  const table = screen.getByRole("table");
  expect(within(table).getByText("Back left")).toBeTruthy();
  expect(within(table).getByText("4 / 5")).toBeTruthy();
  expect(within(table).getByText("0 / 5")).toBeTruthy();

  // Item 4: training test-range overlap notes (count and unchecked).
  expect(screen.getByText(/3 training episodes used places from the test range/i)).toBeTruthy();
  expect(screen.getByText(/Training data was not checked for test-range places/i)).toBeTruthy();

  // Cannot edit try squares or end round; dock has no live-arm controls.
  expect(screen.queryByRole("button", { name: "End round" })).toBeNull();
  expect((screen.getByRole("button", { name: /Try 1/ }) as HTMLButtonElement).disabled).toBe(true);
  expect(dock().queryByRole("button", { name: /^(Start|Run all|Go to start|Load model)$/ })).toBeNull();
});

test("an open automatic test hides End round, shows fixed-start note, and links to Activity", async () => {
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

test("Activity shows Simulation test and an Open results link for a sim_exam job", async () => {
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
  expect(await screen.findByRole("heading", { name: "Simulation test" })).toBeTruthy();
  expect(screen.getByRole("link", { name: "Open results" }).getAttribute("href")).toBe(`#/run/round/${ID}`);
});
