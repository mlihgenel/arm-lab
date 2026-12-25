import { beforeEach, expect, test, vi } from "vitest";
import { json, resetPanel, status } from "../test/panel";
import { loadDoctor, resetDoctor, useDoctor } from "./doctor";
import { usePanel } from "./panel";

const checks = { ok: true, failed: 0, warnings: 0, checks: [] };
let answer: () => Response | Promise<Response>, asked: string[];
beforeEach(() => {
  resetPanel(); resetDoctor(); asked = [];
  answer = () => json({ report: checks, age_s: 3, retry_after_s: 0, error: null });
  vi.stubGlobal("fetch", vi.fn(async (path: string, options?: RequestInit) => { asked.push(`${options?.method ?? "GET"} ${path}`); return answer(); }));
});
test("opening the page runs nothing; the button does", async () => {
  await loadDoctor(); await loadDoctor(true);
  expect(asked).toEqual(["GET /api/doctor", "POST /api/doctor"]);
  expect(useDoctor.getState()).toMatchObject({ report: checks, busy: false, error: "" });
});
test("two presses are one check", async () => {
  await Promise.all([loadDoctor(true), loadDoctor(true)]);
  expect(asked).toHaveLength(1);
});
test("checks that could not finish, and an agent that has none", async () => {
  answer = () => json({ report: null, age_s: 1, retry_after_s: 30, error: "Installation checks could not finish." });
  await loadDoctor(true);
  expect(useDoctor.getState()).toMatchObject({ report: null, error: "Installation checks could not finish." });
  answer = () => json({ error: "x" }, 404);
  await loadDoctor();
  expect(useDoctor.getState()).toMatchObject({ missing: true, error: "" });
});
test("an answer about the device before does not count for this one", async () => {
  let give: (answer: Response) => void = () => {};
  answer = () => new Promise<Response>((resolve) => { give = resolve; });
  const old = loadDoctor(true);
  await vi.waitFor(() => expect(asked).toHaveLength(1));
  usePanel.setState({ status: status({ generation: 2 }) });
  give(json({ report: { ...checks, failed: 3 }, age_s: 0, retry_after_s: 30, error: null }));
  await old;
  expect(useDoctor.getState().report).toBeNull();
});
test("a device that came while the one before was checked is asked about too", async () => {
  let give: (answer: Response) => void = () => {};
  answer = () => (asked.length === 1 ? new Promise<Response>((resolve) => { give = resolve; }) : json({ report: { ...checks, warnings: 4 }, age_s: 1, retry_after_s: 0, error: null }));
  const old = loadDoctor(true);
  await vi.waitFor(() => expect(asked).toHaveLength(1));
  usePanel.setState({ status: status({ generation: 2 }) });
  await loadDoctor(); // the page asks as it changes
  give(json({ report: { ...checks, failed: 3 }, age_s: 0, retry_after_s: 30, error: null }));
  await old;
  await vi.waitFor(() => expect(useDoctor.getState().report).toMatchObject({ warnings: 4 }));
  expect(asked).toEqual(["POST /api/doctor", "GET /api/doctor"]);
});
