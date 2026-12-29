import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test, vi } from "vitest";
import { App } from "../../App";
import { live } from "../../api/live";
import { resetConfig } from "../../state/config";
import { modelRequest, resetModels } from "../../state/models";
import { usePanel } from "../../state/panel";
import { ack, front, json, resetPanel, robot, screenWidth, status } from "../../test/panel";

vi.mock("../../stage/loadRenderer", () => ({ loadRenderer: async () => null }));
type Over = Parameters<typeof status>[0];
let sent: string[];
let args: Record<string, unknown>[];
let models: Record<string, unknown>[];
let refuse: Record<string, string>;
const a = { id: "aaa", dataset: "pencil", steps: 20000, finished_at: "2026-12-24T10:00:00Z", downloaded: true, problem: null, calibration_known: true, job: null, tries: [] as object[] };

beforeEach(() => {
  localStorage.clear();
  screenWidth(1366);
  location.hash = "#/run";
  sent = []; args = []; models = [a]; refuse = {};
  resetConfig();
  resetModels();
  vi.spyOn(live, "camera").mockReturnValue(() => {});
  vi.spyOn(live, "joints").mockReturnValue(() => {});
  vi.stubGlobal("fetch", vi.fn(async (path: string, init?: RequestInit) => {
    if (path === "/api/robot") return json(robot);
    if (path === "/api/config") return json({ generation: 1, mode: "run", cameras: {}, loop: { record_hz: 30 } });
    if (path === "/api/datasets") return json({ datasets: [] });
    if (path === "/api/models") return json({ ok: true, models });
    if (path === "/api/evaluations") return json({ rounds: [], broken: [] });
    if (path === "/api/stop") { sent.push("STOP"); return ack("stop"); }
    if (path.startsWith("/api/models/")) {
      const what = path.slice("/api/models/".length);
      sent.push(what); args.push(JSON.parse(String(init!.body)));
      return refuse[what] ? json({ ok: false, error: refuse[what] }, 409) : json({ ok: true });
    }
    if (path !== "/api/cmd") return json({ ok: true });
    const command = JSON.parse(String(init!.body));
    sent.push(command.type); args.push(command.args);
    return ack(command.type);
  }));
});
const policy = (more: object = {}) => ({ model: "aaa", name: "pencil", state: "ready", at_start: false, start_problem: null, attempt: null, attempt_end: null, attempt_s: null, message: null, device: "mps", answer_ms: 42, ...more });
const base: Over = { cameras: front };
async function show(over: object = {}) {
  resetPanel({ ...base, ...over });
  render(<App />);
  await act(async () => {});
}
const become = (over: object) => act(async () => usePanel.setState({ status: status({ ...base, ...over }) }));
const settle = () => act(() => new Promise((done) => setTimeout(done, 850)));
const dock = () => within(screen.getByRole("group", { name: "Controls" }));
const button = (name: string) => dock().getByRole("button", { name }) as HTMLButtonElement;
const ready = policy({ at_start: true });
const ended = policy({ attempt: "t1", attempt_end: "time", attempt_s: 25 });

test("a gripper that is turned otherwise than in the training is said and turned", async () => {
  models = [{ ...a, gripper_turn: 270 }];
  await show({ sim: true, sim_scene: "cube", sim_gripper_turn: 0, policy: ready });
  expect(screen.getByText(/learned with the gripper turned 270°, and now it is turned 0°/)).toBeTruthy();
  await userEvent.click(screen.getByRole("button", { name: "Turn it to 270°" }));
  expect(sent).toContain("sim_gripper");
  expect(args[sent.indexOf("sim_gripper")]).toEqual({ turn: 270 });
  await become({ sim: true, sim_scene: "cube", sim_gripper_turn: 270, policy: ready });
  expect(screen.queryByText(/learned with the gripper turned/)).toBeNull();
});

test.each([
  ["nobody knows how it was turned", { gripper_turn: null }, { sim: true, sim_scene: "cube", sim_gripper_turn: 90 }],
  ["an older agent does not say it", {}, { sim: true, sim_scene: "cube", sim_gripper_turn: 90 }],
  ["it is a real arm", { gripper_turn: 270 }, { sim: false, sim_gripper_turn: null }],
])("nothing is said about the gripper when %s", async (_, more, over) => {
  models = [{ ...a, ...more }];
  await show({ policy: ready, ...over });
  expect(screen.queryByText(/learned with the gripper turned/)).toBeNull();
});

const away = { ...a, downloaded: false };
test.each([
  ["Download", away, { state: "DISCONNECTED" }, "aaa/download", {}],
  ["Load model", a, { state: "DISCONNECTED" }, "aaa/load", {}],
  ["Connect", a, { state: "DISCONNECTED", policy: policy() }, "connect", {}],
  ["Go to start", a, { policy: policy() }, "policy_home", { model: "aaa" }],
  ["Start", a, { policy: ready }, "policy_start", { model: "aaa", seconds: 25, look_every_s: 2.8 }],
] as [string, object, object, string, object][])("one button is always the next step: %s", async (label, model, over, type, with_) => {
  models = [model as typeof a];
  await show(over);
  await settle();
  await userEvent.click(button(label));
  if (screen.queryByRole("dialog")) await userEvent.click(screen.getByRole("button", { name: "Yes, move the arm" }));
  expect(sent).toEqual([type]);
  expect(args).toEqual([with_]);
});
test("a step that is under way cannot be pressed", async () => {
  await show({ state: "DISCONNECTED", policy: policy({ state: "loading" }) });
  expect(button("Loading model…").disabled).toBe(true);
  await become({ state: "CONNECTING", policy: policy() });
  expect(button("Connecting…").disabled).toBe(true);
  await become({ state: "PARKING", policy: policy() });
  expect(button("Moving…").disabled).toBe(true);
});
test("the first move of a model asks once, and again after the model was loaded again", async () => {
  await show({ policy: ready });
  await settle();
  await userEvent.click(button("Start"));
  expect(sent).toEqual([]);
  await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Yes, move the arm" }));
  await userEvent.click(button("Start"));
  expect(sent).toEqual(["policy_start", "policy_start"]);
  await become({ policy: policy({ state: "loading" }) });
  await become({ policy: ready });
  await settle();
  await userEvent.click(button("Start"));
  expect(screen.getByRole("dialog")).toBeTruthy();
  expect(sent).toHaveLength(2);
});
test("the question before a move closes when that step is over", async () => {
  await show({ policy: ready });
  await settle();
  await userEvent.click(button("Start"));
  expect(screen.getByRole("dialog")).toBeTruthy();
  await become({ state: "ESTOP", policy: ready });
  expect(screen.queryByRole("dialog")).toBeNull();
});
test("Stop is there while the model runs, with the time", async () => {
  await show({ state: "POLICY", job: { phase: "running", elapsed_s: 12, duration_s: 25 }, policy: policy() });
  expect(screen.getByText("12.0 / 25 s")).toBeTruthy();
  expect(dock().queryByRole("button", { name: "Start" })).toBeNull();
  await userEvent.click(button("Stop"));
  expect(sent).toEqual(["STOP"]);
});
test("a run that an AI app started is not asked about", async () => {
  await show({ policy: { ...ended, attempt_by: "Claude" } });
  expect(dock().getByText("The time was up after 25 s. The arm holds its position.")).toBeTruthy();
  expect(dock().queryByRole("button", { name: "It worked" })).toBeNull();
});
test("after a run it asks whether it worked, and keeps the answer once", async () => {
  await show({ policy: ended });
  expect(dock().getByText("The time was up after 25 s. The arm holds its position.")).toBeTruthy();
  models = [{ ...a, tries: [{ id: "t1", worked: true, target: "real" }] }];
  await userEvent.click(button("It worked"));
  expect(sent).toEqual(["aaa/try"]);
  expect(args).toEqual([{ attempt: "t1", worked: true }]);
  await waitFor(() => expect(dock().queryByRole("button", { name: "It worked" })).toBeNull());
  expect(screen.getByText("Real arm: 1 of 1 worked")).toBeTruthy();
});
test("tries of the real and the simulated arm are counted apart", async () => {
  const tries = (target: string, ...worked: boolean[]) => worked.map((one, i) => ({ id: `${target}${i}`, worked: one, target }));
  models = [{ ...a, tries: [...tries("sim", true, true), ...tries("real", false, true, false), ...tries("unknown", true)] }];
  await show();
  expect(screen.getByText("Real arm: 1 of 3 worked")).toBeTruthy();
  expect(screen.getByText("Simulation: 2 of 2 worked")).toBeTruthy();
  expect(screen.getByText("Arm not noted: 1 of 1 worked")).toBeTruthy();
});
test("a long list of models can be searched", async () => {
  models = Array.from({ length: 9 }, (_, i) => ({ ...a, id: `m${i}`, dataset: i === 4 ? "cube" : `pencil${i}` }));
  await show();
  await userEvent.type(screen.getByLabelText("Find a model"), "CUB");
  expect(within(screen.getByLabelText("Model")).getAllByRole("option").map((one) => (one as HTMLOptionElement).value)).toEqual(["m0", "m4"]); // the chosen one stays
});
test("the next try never starts by itself", async () => {
  await show({ policy: ended });
  await userEvent.click(button("It did not"));
  await become({ policy: { ...ended, at_start: true } });
  await settle();
  expect(sent).toEqual(["aaa/try"]);
});
test.each([
  ["a calibration that changed", { policy: policy({ start_problem: "calibration" }) }, /calibrated again after these recordings/],
  ["a silent camera", { policy: policy({ at_start: true, start_problem: "camera" }) }, /A camera sends no pictures/],
  ["teleop", { state: "TELEOP", job: { phase: "follow" }, policy: policy() }, /Stop teleop first/],
  ["E-STOP", { state: "ESTOP", policy: policy() }, /Unlock the arm/],
] as [string, object, RegExp][])("%s is named and nothing can start", async (_, over, why) => {
  await show(over);
  expect(dock().getByText(why)).toBeTruthy();
  expect(button((over as { policy: { at_start: boolean } }).policy.at_start ? "Start" : "Go to start").disabled).toBe(true);
});
test("a model that does not fit says why and cannot be loaded", async () => {
  models = [{ ...a, problem: "The model needs a camera named 'wrist'" }];
  await show();
  expect(dock().getByText("The model needs a camera named 'wrist'")).toBeTruthy();
  expect(button("Load model").disabled).toBe(true);
});
test("a failed model says why and can be loaded again", async () => {
  await show({ policy: policy({ state: "failed", message: "it ran out of memory" }) });
  expect(dock().getByText("The model stopped: it ran out of memory")).toBeTruthy();
  expect(button("Load model").disabled).toBe(false);
});
test("a refusal of the agent is shown", async () => {
  refuse["aaa/load"] = "A recording needs the processor.";
  await show();
  await settle();
  await userEvent.click(button("Load model"));
  expect(await screen.findByText("A recording needs the processor.")).toBeTruthy();
});
test("one lost answer does not freeze the progress of a download", async () => {
  const row = (progress: number) => [{ ...a, downloaded: false, job: { id: "j", state: "running", progress, message: "" } }];
  models = row(0.4);
  await show({ state: "DISCONNECTED" });
  const usual = vi.mocked(fetch).getMockImplementation()!;
  let lost = 0;
  vi.mocked(fetch).mockImplementation(async (path, init) => {
    if (path === "/api/models" && !lost++) throw new TypeError("lost");
    return usual(path, init);
  });
  models = row(0.8);
  await waitFor(() => expect(button("Downloading 80%")).toBeTruthy(), { timeout: 4000 });
  expect(lost).toBeGreaterThan(1);
});
test("a download shows its progress", async () => {
  models = [{ ...a, downloaded: false, job: { id: "j", state: "running", progress: 0.4, message: "" } }];
  await show();
  expect(button("Downloading 40%").disabled).toBe(true);
});
test("a wrong time cannot be sent", async () => {
  await show({ policy: ready });
  await userEvent.clear(screen.getByLabelText("Time"));
  await userEvent.type(screen.getByLabelText("Time"), "999");
  expect(button("Start").disabled).toBe(true);
  expect(dock().getByText("The time must be 1 to 300 seconds.")).toBeTruthy();
});
test("the address chooses the model, and an unknown one is named", async () => {
  models = [a, { ...a, id: "bbb", dataset: "cube" }];
  location.hash = "#/run/bbb";
  await show();
  expect((screen.getByLabelText("Model") as HTMLSelectElement).value).toBe("bbb");
  await userEvent.selectOptions(screen.getByLabelText("Model"), "aaa");
  expect(location.hash).toBe("#/run/aaa");
  await act(async () => { location.hash = "#/run/gone"; window.dispatchEvent(new HashChangeEvent("hashchange")); });
  expect(dock().getByText(/no finished model with this address/)).toBeTruthy();
});
test("without a model the page leads to Training", async () => {
  models = [];
  await show();
  expect(screen.getByText("There is no finished model yet. Train one first.")).toBeTruthy();
  expect(screen.getAllByRole("link", { name: /train/i }).map((link) => link.getAttribute("href"))).toEqual(["#/training", "#/training"]);
});
test("releasing a model keeps it chosen", async () => {
  models = [{ ...a, id: "bbb" }, a];
  await show({ policy: policy() });
  expect((screen.getByLabelText("Model") as HTMLSelectElement).value).toBe("aaa");
  await userEvent.click(screen.getByRole("button", { name: "More settings" }));
  await userEvent.click(screen.getByRole("button", { name: "Release the model" }));
  expect(sent).toEqual(["unload"]);
  await become({});
  expect((screen.getByLabelText("Model") as HTMLSelectElement).value).toBe("aaa");
});
test("a running recording is linked instead of a model step", async () => {
  await show({ state: "RECORDING", job: { phase: "recording", dataset: "d", episode: 0, episodes_total: 2 } });
  expect(dock().getByRole("link", { name: "Go to Record" })).toBeTruthy();
  expect(dock().queryByRole("button", { name: "Load model" })).toBeNull();
});
test("Operate links to Run while a model drives the arm", async () => {
  location.hash = "#/operate";
  await show({ state: "POLICY", job: { phase: "running", elapsed_s: 1, duration_s: 25 }, policy: policy() });
  expect(dock().getByRole("link", { name: "Go to Run" }).getAttribute("href")).toBe("#/run");
});

test("a download that begins here is among the jobs at once", async () => {
  await modelRequest("aaa/download");
  expect(vi.mocked(fetch).mock.calls.map(([path]) => path)).toContain("/api/jobs");
});
