import { expect, test } from "vitest";
import { parseRoute } from "./routes";

test("old addresses lead to the new pages", () => {
  for (const [old, now] of [
    ["#/control", "#/operate"], ["#/simulation", "#/operate"], ["#/jobs", "#/activity"],
    ["#/health", "#/diagnostics"], ["#/health/arms", "#/diagnostics"],
    ["#/models", "#/training/models"], ["#/models/abc", "#/training/model/abc"],
    ["#/experiments", "#/training/experiments"], ["#/experiments/e1", "#/training/experiments/e1"], // the links of the assistant
  ]) expect(parseRoute(old!).moved, old).toBe(now);
  expect(parseRoute("#/operate").moved).toBeNull();
});

test("an address has a page and decoded parts", () => {
  expect(parseRoute("#/datasets/id%3A7/episodes/3")).toEqual({ page: "datasets", parts: ["id:7", "episodes", "3"], moved: null });
  expect(parseRoute("#/training/")).toMatchObject({ page: "training", parts: [] });
  for (const odd of ["", "#", "#/nowhere", "#/__proto__"]) expect(parseRoute(odd)).toMatchObject({ page: "home", parts: [] });
  expect(parseRoute("#/datasets/%E0%A4%A").parts).toEqual(["%E0%A4%A"]);
});
