import { afterEach, beforeEach, expect, test } from "vitest";
import { resetPanel } from "../test/panel";
import { tellsItself, watchFinishedJobs } from "./jobNews";
import { resetJobs, useJobs, type JobRow } from "./jobs";
import { usePanel } from "./panel";

const job = (id: string, state: string, over: Partial<JobRow> = {}): JobRow => ({ id, kind: "hub_push", dataset: "pencil", state, progress: null, phase: null, message: null, ...over });
const read = (...jobs: JobRow[]) => useJobs.setState({ jobs, jobsLoaded: true });
const said = () => usePanel.getState().notices.map(({ text, tone }) => [text, tone]);

let off = () => {};
beforeEach(() => { resetPanel(); resetJobs(); location.hash = "#/operate"; off = watchFinishedJobs(); });
afterEach(() => { off(); tellsItself.clear(); });

test("a job that ends while another page is open is told once, and what ended before is not", () => {
  read(job("old", "done"), job("a", "running"));
  expect(said()).toEqual([]);
  read(job("old", "done"), job("a", "done"));
  read(job("old", "done"), job("a", "done"));
  expect(said()).toEqual([["Upload to Hugging Face finished: pencil", "ok"]]);
});
test("a job that did not end well is a problem", () => {
  read(job("a", "running"), job("b", "running", { kind: "sim_generate", dataset: null }));
  read(job("a", "lost"), job("b", "done", { kind: "sim_generate", dataset: null }));
  expect(said()).toEqual([["Upload to Hugging Face stopped unexpectedly: pencil", "stop"], ["Generate episodes finished", "ok"]]);
});
test("Activity shows it already, and it is not told later either", () => {
  read(job("a", "running"));
  location.hash = "#/activity";
  read(job("a", "done"));
  location.hash = "#/operate";
  read(job("a", "done"));
  expect(said()).toEqual([]);
});
test("a page that tells the end itself is not doubled", () => {
  tellsItself.set("a", "all"); tellsItself.set("b", "done"); tellsItself.set("c", "done");
  read(job("a", "running"), job("b", "running"), job("c", "running"));
  read(job("a", "failed"), job("b", "done"), job("c", "failed"));
  expect(said()).toEqual([["Upload to Hugging Face failed: pencil", "stop"]]);
});
