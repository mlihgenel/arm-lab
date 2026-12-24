import { beforeEach, expect, test, vi } from "vitest";
import { ack, json, resetPanel, status } from "../test/panel";
import { receive, usePanel } from "./panel";

let fetch: ReturnType<typeof vi.fn>;
const taken = () => fetch.mock.calls.filter(([path]) => path === "/api/session/take").length;
beforeEach(() => {
  fetch = vi.fn(async () => json({ ok: true }));
  vi.stubGlobal("fetch", fetch);
  resetPanel(null);
});

test("a page that just opened takes free control once", () => {
  receive(status({ operator: false, control_free: true }));
  receive(status({ operator: false, control_free: true }));
  expect(taken()).toBe(1);
});

test("control that becomes free later is not taken", () => {
  receive(status({ operator: true }));
  receive(status({ operator: false, control_free: true }));
  expect(taken()).toBe(0);
});

test("control is not taken from an agent that does not answer", () => {
  receive(status({ operator: false, control_free: true, worker_stale: true }));
  expect(taken()).toBe(0);
});

test("a press while the stop is on its way does not start a second one", async () => {
  let answer!: (response: Response) => void;
  fetch.mockImplementation(() => new Promise<Response>((resolve) => { answer = resolve; }));
  const { pressEstop } = await import("./panel");
  const first = pressEstop();
  await pressEstop();
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(usePanel.getState().estop).toBe("sending");
  answer(ack("estop"));
  await first;
  expect(usePanel.getState().estop).toBe("confirmed");
});
