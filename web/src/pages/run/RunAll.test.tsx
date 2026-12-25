import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test, vi } from "vitest";
import { usePanel } from "../../state/panel";
import { A, agent, B, become, dock, ended, ID, policy, press, resetAgent, show, simRound, types, wait } from "../../test/round";

vi.mock("../../stage/loadRenderer", () => ({ loadRenderer: async () => null }));
beforeEach(resetAgent);

/** Run all, up to the running model of the first try. */
async function runAll() {
  agent.kept = simRound();
  await show({ policy: policy(B) });
  await wait();
  await press("Run all");
  await waitFor(() => expect(types()).toEqual(["policy_home"]));
  await become({ state: "PARKING", policy: policy(B) });
  await become({ policy: policy(B, { at_start: true }) });
  await waitFor(() => expect(agent.sent.at(-1)).toEqual(["sim_reset", { seed: 20 }]));
  await become({ sim_seed: 20, policy: policy(B, { at_start: true }) });
  await waitFor(() => expect(agent.sent.at(-1)).toEqual(["policy_start", { model: B, seconds: 20, look_every_s: 1.5, trial: `${ID}/0`, seed: 20, stops: 0 }]));
  await become({ state: "POLICY", job: { phase: "running", elapsed_s: 1, duration_s: 20 }, policy: policy(B) });
  agent.sent = [];
}
test("Run all does one try after the other, and the simulation says whether it worked", async () => {
  await runAll();
  await become({ sim_success: true, policy: ended(B, 0) });
  await waitFor(() => expect(agent.sent[0]).toEqual(["evaluations/ID/try", { n: 0, attempt: "t0", worked: true, auto: true }]), { timeout: 3000 });
  await waitFor(() => expect(agent.sent[1]).toEqual([`models/${A}/load`, {}]));
  await become({ state: "IDLE", policy: policy(A, { state: "loading" }) });
  await become({ policy: policy(A) });
  await waitFor(() => expect(agent.sent[2]).toEqual(["policy_home", { model: A, stops: 0 }]));
  expect(agent.sent).toHaveLength(3);
});
test.each([
  ["E-STOP", async () => { await become({ state: "ESTOP", policy: ended(B, 0, { attempt_end: "estop" }) }); await become({ policy: ended(B, 0, { attempt_end: "estop", at_start: true }) }); }],
  ["Stop", async () => { await press("Stop"); await become({ sim_success: true, policy: ended(B, 0, { attempt_end: "stop", at_start: true }) }); }],
  ["Stop of another tab", async () => { await become({ sim_success: true, policy: ended(B, 0, { attempt_end: "stop", at_start: true }) }); }],
  ["a lost link", async () => { await act(async () => usePanel.setState({ link: "lost" })); await become({ sim_success: true, policy: ended(B, 0, { at_start: true }) }); }],
  ["lost control", async () => { await become({ operator: false, state: "POLICY", policy: policy(B) }); await become({ sim_success: true, policy: ended(B, 0, { at_start: true }) }); }],
  ["a problem", async () => { await become({ policy: ended(B, 0, { attempt_end: "problem", at_start: true }) }); }],
  ["an unknown result", async () => { await become({ sim_success: null, policy: ended(B, 0, { at_start: true }) }); }],
] as [string, () => Promise<void>][])("Run all stops on %s, and nothing goes on by itself", async (_, happen) => {
  await runAll();
  await happen();
  await wait(1500);
  expect(types().filter((type) => type !== "stop")).toEqual([]);
  // the person says what it was, and still the arm does not move (the object may be put back)
  const answer = dock().queryByRole("button", { name: "It worked" }) ?? dock().getByRole("button", { name: "Try this one again" });
  await userEvent.click(answer);
  await wait(1500);
  expect(types().filter((type) => ["policy_home", "policy_start"].includes(type))).toEqual([]);
});
test("Run all ends with the page", async () => {
  await runAll();
  await act(async () => { location.hash = "#/operate"; window.dispatchEvent(new HashChangeEvent("hashchange")); });
  await become({ sim_success: true, policy: ended(B, 0, { at_start: true }) });
  await act(async () => { location.hash = `#/run/round/${ID}`; window.dispatchEvent(new HashChangeEvent("hashchange")); });
  await wait(1500);
  expect(agent.sent).toEqual([]);
});
test("Run all stops when a step is refused", async () => {
  agent.kept = simRound();
  agent.refuse.policy_home = "Not now.";
  await show({ policy: policy(B) });
  await wait();
  await press("Run all");
  expect(await screen.findByText("Not now.")).toBeTruthy();
  await wait(1200);
  expect(types()).toEqual(["policy_home"]);
  expect(dock().getByRole("button", { name: "Run all" })).toBeTruthy();
});
test("a Stop of another tab on the way to the start ends Run all, also when the arm is there already", async () => {
  agent.kept = simRound();
  await show({ policy: policy(B) });
  await wait();
  await press("Run all");
  await become({ state: "PARKING", policy: policy(B) });
  await become({ stops: 1, policy: policy(B, { at_start: true }) });
  await wait(1200);
  expect(types().filter((type) => type !== "sim_reset")).toEqual(["policy_home"]);
  expect(dock().getByRole("button", { name: "Run all" })).toBeTruthy();
});
test("Run all is over with the last try", async () => {
  await runAll();
  agent.kept = { ...agent.kept, plan: agent.kept.plan.slice(0, 1) };
  const usual = vi.mocked(fetch).getMockImplementation()!;
  vi.mocked(fetch).mockImplementation(async (path, init) => {
    const answer = await usual(path, init);
    if (!String(path).endsWith("/try")) return answer;
    agent.kept = { ...agent.kept, closed_at: "2026-12-24T11:00:00" };
    return new Response(JSON.stringify({ ok: true, round: agent.kept, report: agent.said }));
  });
  await become({ sim_success: true, policy: ended(B, 0) });
  await waitFor(() => expect(dock().getByText("The round is over.")).toBeTruthy(), { timeout: 3000 });
  expect((dock().getByRole("button", { name: "Stop" }) as HTMLButtonElement).disabled).toBe(true);
});
