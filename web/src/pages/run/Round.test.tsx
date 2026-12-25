import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test, vi } from "vitest";
import type { Report, Round } from "../../state/rounds";
import { json } from "../../test/panel";
import { A, agent, B, become, dock, ended, ID, model, policy, press, report, resetAgent, round, show, simRound, tried, types, wait, yes } from "../../test/round";

vi.mock("../../stage/loadRenderer", () => ({ loadRenderer: async () => null }));
beforeEach(resetAgent);

test("a try goes from loading its model to a start with the settings of the round", async () => {
  await show({ policy: policy(A, { at_start: true }) });
  expect(dock().getByText("Try 1 of 4")).toBeTruthy();
  await wait();
  await press("Load model"); // the first try is for the other model
  expect(agent.sent.pop()).toEqual([`models/${B}/load`, {}]);
  await become({ policy: policy(B) });
  await wait();
  expect(dock().getByText(/Put the object at place 2/)).toBeTruthy();
  await press("Go to start");
  await yes();
  await become({ policy: policy(B, { at_start: true }) });
  await wait();
  await press("Start");
  expect(agent.sent).toEqual([["policy_home", { model: B }], ["policy_start", { model: B, seconds: 20, look_every_s: 1.5, trial: `${ID}/0` }]]);
});
test("on the real arm the next try never starts by itself", async () => {
  await show({ policy: policy(B, { at_start: true }) });
  expect(screen.queryByRole("button", { name: "Run all" })).toBeNull();
  await wait();
  await press("Start");
  await yes();
  await become({ policy: ended(B, 0, { at_start: true }) });
  await press("It worked");
  await become({ policy: ended(B, 0, { at_start: true }) });
  await wait(1200);
  // the model of the next try is loaded: that moves nothing
  expect(types()).toEqual(["policy_start", "evaluations/ID/try", `models/${A}/load`]);
  await become({ policy: policy(A, { at_start: true }) });
  await wait(1200);
  expect(types()).toHaveLength(3);
  expect(dock().getByText("Try 2 of 4")).toBeTruthy();
});
test("opening a round does nothing by itself", async () => {
  await show({ policy: policy(A) });
  await wait(1200);
  expect(agent.sent).toEqual([]);
});
test("a try that did not work asks why, once", async () => {
  await show({ policy: ended(B, 0) });
  expect(dock().queryByRole("button", { name: "Go to start" })).toBeNull();
  await press("It did not");
  const dialog = within(screen.getByRole("dialog"));
  await userEvent.type(dialog.getByLabelText("Note (optional)"), "too fast");
  await userEvent.click(dialog.getByRole("button", { name: "Lost the grip" }));
  expect(agent.sent[0]).toEqual(["evaluations/ID/try", { n: 0, attempt: "t0", worked: false, why: "grip", note: "too fast" }]);
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(dock().queryByRole("button", { name: "It did not" })).toBeNull();
});
test("a model that broke is no failure: only trying again is offered", async () => {
  await show({ policy: ended(B, 0, { attempt_end: "problem", message: "the camera went away" }) });
  expect(dock().queryByRole("button", { name: "It did not" })).toBeNull();
  await press("Try this one again");
  expect(agent.sent).toEqual([["evaluations/ID/try", { n: 0, attempt: "t0", worked: null }]]);
  expect(dock().getByText("Try 1 of 4")).toBeTruthy();
});
test("a result can be corrected later", async () => {
  agent.kept = round({ tries: [tried(0, false, { why: "grip" })] });
  await show({ policy: policy(A) });
  await userEvent.click(screen.getByRole("button", { name: "Try 1: Lost the grip" }));
  await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "It worked" }));
  expect(agent.sent).toEqual([["evaluations/ID/try", { n: 0, attempt: "t0", worked: true }]]);
  expect(await screen.findByRole("button", { name: "Try 1: It worked" })).toBeTruthy();
});
test("a free try is not taken for one of the round, nor the other way round", async () => {
  await show({ policy: ended(B, 0, { attempt_trial: null }) });
  expect(dock().queryByRole("button", { name: "It worked" })).toBeNull();
  await act(async () => { location.hash = `#/run/${B}`; window.dispatchEvent(new HashChangeEvent("hashchange")); });
  expect(dock().getByRole("button", { name: "It worked" })).toBeTruthy();
  await become({ policy: ended(B, 0) });
  expect(dock().queryByRole("button", { name: "It worked" })).toBeNull();
  expect(dock().getByRole("link", { name: "Back to the round" }).getAttribute("href")).toBe(`#/run/round/${ID}`);
});
test.each([
  ["the real arm", { sim: false, sim_scene: null, sim_scene_id: null }, /made in the simulation/],
  ["another scene", { sim_scene: "pencil", sim_scene_id: "s2" }, /scene is not the one/],
  ["a changed scene", { sim_scene_id: "s3" }, /scene is not the one/],
  ["a turned gripper", { sim_gripper_turn: 90 }, /scene is not the one/],
] as [string, object, RegExp][])("a simulated round cannot go on with %s", async (_, over, why) => {
  agent.kept = simRound();
  await show({ ...over, policy: policy(B, { at_start: true }) });
  await wait();
  expect(dock().getByText(why)).toBeTruthy();
  expect((dock().getByRole("button", { name: /^(Start|Place the object)$/ }) as HTMLButtonElement).disabled).toBe(true);
  expect(screen.queryByRole("button", { name: "Run all" })).toBeNull();
});

test("a blind round shows no model name until it is over", async () => {
  agent.kept = round({ blind: true, tries: [tried(0, true)] });
  await show({ policy: policy(A, { at_start: true }) });
  const seen = () => `${document.documentElement.textContent} ${[...document.querySelectorAll("*")].flatMap((one) => ["title", "aria-label", "href", "value"].map((name) => one.getAttribute(name) ?? "")).join(" ")} ${document.title} ${location.hash}`;
  for (const secret of ["pencil", "secret-name", "100 steps", "200 steps", A, B]) expect(seen()).not.toContain(secret);
  expect(dock().getByText(/Model 1/)).toBeTruthy();
  expect(screen.getByText(/results are hidden until the round is over/i)).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Export CSV" })).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "End round" }));
  await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "End round" }));
  expect(await screen.findByText(/Model 1 · pencil · 100 steps/)).toBeTruthy();
  expect(dock().queryByRole("button", { name: "Start" })).toBeNull();
});

const result = async (over: Partial<Report>, more: Partial<Round> = {}) => { agent.kept = round({ closed_at: "2026-12-24T11:00:00", ...more }); agent.said = report(over); await show(); };
test("few tries give a careful sentence", async () => {
  await result({ few: true });
  expect(screen.getByText("Few tries: treat this as a hint.")).toBeTruthy();
  expect(screen.getByText(/did better at 6 places and worse at 1/).textContent).not.toMatch(/sure|chance/);
});
test("the report says how sure the difference is", async () => {
  await result({});
  expect(screen.getByText("14 of 20 worked (70%)")).toBeTruthy();
  expect(screen.getAllByText(/likely between 48% and 86%/)).toHaveLength(2);
  expect(screen.getByText("pencil · 200 steps did better at 6 places and worse at 1. That is not enough to be sure (p = 0.125).")).toBeTruthy();
});
test("a clear difference is called one", async () => {
  await result({ compare: { better: [1, 2, 3, 4, 5, 6, 7, 8, 9], worse: [10], same: 10, other_place: 2, p: 0.0224 } });
  expect(screen.getByText(/That is unlikely to be chance \(p = 0.022\)/)).toBeTruthy();
  expect(screen.getByText(/2 places are left out/)).toBeTruthy();
});
test("a tiny p is not written as a rounded one", async () => {
  await result({ compare: { better: Array.from({ length: 15 }, (_, i) => i + 1), worse: [], same: 5, other_place: 0, p: 0.00006 } });
  expect(screen.getByText(/That is unlikely to be chance \(p < 0.001\)/)).toBeTruthy();
});
test.each([["mock", false], ["real", true]] as const)("a round of the %s arm does not go on with the other one", async (target, mock) => {
  agent.kept = round({ target });
  await show({ mock, policy: policy(B, { at_start: true }) });
  await wait();
  expect(dock().getByText(target === "mock" ? /made with the mock arm/ : /made with the real arm/)).toBeTruthy();
  expect((dock().getByRole("button", { name: "Start" }) as HTMLButtonElement).disabled).toBe(true);
});
test("without a difference it says so", async () => {
  await result({ compare: { better: [], worse: [], same: 20, other_place: 0, p: 1 } });
  expect(screen.getByText("Both models gave the same result at every place.")).toBeTruthy();
});

test("a new round is made from the list of models", async () => {
  location.hash = "#/run";
  agent.models = [model(A, "pencil"), model(B, "cube"), model("cccccccccccc", "far", { downloaded: false }), model("dddddddddddd", "odd", { problem: "needs a camera" })];
  await show();
  expect(screen.getByText("bad.json cannot be read.")).toBeTruthy();
  expect(screen.getByRole("link", { name: /Which is better/ }).getAttribute("href")).toBe(`#/run/round/${ID}`);
  await userEvent.click(screen.getByRole("button", { name: "New round" }));
  const dialog = within(screen.getByRole("dialog"));
  expect((dialog.getByRole("checkbox", { name: /^far/ }) as HTMLInputElement).disabled).toBe(true);
  expect((dialog.getByRole("checkbox", { name: /^odd/ }) as HTMLInputElement).disabled).toBe(true);
  const make = () => dialog.getByRole("button", { name: "Make the round" }) as HTMLButtonElement;
  expect(make().disabled).toBe(true);
  expect(dialog.queryByText(/tries in all/)).toBeNull();
  await userEvent.type(dialog.getByLabelText("Find a model"), "cub");
  expect(dialog.queryByRole("checkbox", { name: /^pencil/ })).toBeNull();
  await userEvent.click(dialog.getByRole("checkbox", { name: /^cube/ }));
  await userEvent.clear(dialog.getByLabelText("Find a model"));
  await userEvent.click(dialog.getByRole("checkbox", { name: /^pencil/ }));
  await userEvent.type(dialog.getByLabelText("Name"), "A or B");
  await userEvent.clear(dialog.getByLabelText("Tries for each model"));
  await userEvent.type(dialog.getByLabelText("Tries for each model"), "3");
  await userEvent.click(dialog.getByRole("checkbox", { name: /Hide which model/ }));
  await userEvent.click(make());
  expect(agent.sent).toEqual([["evaluations", { title: "A or B", models: [B, A], places: [1, 2, 3], seconds: 25, look_every_s: 2.8, blind: true }]]);
  await waitFor(() => expect(location.hash).toBe(`#/run/round/${ID}`));
});
test("a model that is not on this computer is named by its place in the round", async () => {
  agent.kept = round({ blind: true });
  agent.models = [model(A, "pencil")];
  await show();
  expect(dock().getByText("This model is not on this computer.")).toBeTruthy();
  expect((dock().getByRole("button", { name: "Load model" }) as HTMLButtonElement).disabled).toBe(true);
});
test("a round that does not exist is named", async () => {
  location.hash = "#/run/round/ffffffffffff";
  const usual = vi.mocked(fetch).getMockImplementation()!;
  vi.mocked(fetch).mockImplementation(async (path, init) => (String(path).includes("ffffffffffff") ? json({ ok: false, error: "There is no such round." }, 404) : usual(path, init)));
  await show();
  expect(await screen.findByText("There is no such round.")).toBeTruthy();
});
