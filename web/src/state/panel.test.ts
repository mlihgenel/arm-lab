import { beforeEach, expect, test, vi } from "vitest";
import { live } from "../api/live";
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

test("the time to take control begins with the first answer, however late it comes", () => {
  vi.useFakeTimers();
  vi.advanceTimersByTime(20_000); // a computer that starts arm-lab for the first time
  receive(status({ operator: false, control_free: true, worker_stale: true }));
  vi.advanceTimersByTime(5000);
  receive(status({ operator: false, control_free: true }));
  expect(taken()).toBe(1);
  vi.useRealTimers();
});
test("control that is still held by the page before a reload is taken as it gets free, not later", () => {
  vi.useFakeTimers();
  receive(status({ operator: false, control_free: false }));
  vi.advanceTimersByTime(2000);
  receive(status({ operator: false, control_free: true }));
  expect(taken()).toBe(1);
  resetPanel(null); usePanel.setState({ mayTakeControl: true });
  receive(status({ operator: false, control_free: false }));
  vi.advanceTimersByTime(4000);
  receive(status({ operator: false, control_free: true }));
  expect(taken()).toBe(1);
  vi.useRealTimers();
});
test("a refused try is made again while the page is new", async () => {
  vi.mocked(fetch).mockImplementationOnce(async () => json({ error: "The control worker is unresponsive." }, 503));
  receive(status({ operator: false, control_free: true }));
  await vi.waitFor(() => expect(usePanel.getState().mayTakeControl).toBe(true));
  receive(status({ operator: false, control_free: true }));
  expect(taken()).toBe(2);
});
test("control that the person gave back is not taken again by a try that failed late", async () => {
  let fail!: (answer: Response) => void;
  vi.mocked(fetch).mockImplementationOnce(() => new Promise((resolve) => { fail = resolve; }));
  receive(status({ operator: false, control_free: true }));
  receive(status({ operator: true })); // by hand
  receive(status({ operator: false, control_free: true })); // and given back
  fail(json({ error: "late" }, 409));
  await new Promise((resolve) => setTimeout(resolve));
  receive(status({ operator: false, control_free: true }));
  expect(taken()).toBe(1);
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

test("an accepted link brings where the device list is", async () => {
  vi.stubGlobal("WebSocket", class { close() {} });
  fetch.mockImplementation(async () => json({ tab: "t", proof: "p" }));
  location.hash = "#pair=good&launcher=8791";
  const { start } = await import("./panel");
  await start();
  expect(usePanel.getState().access).toBe("open");
  expect(sessionStorage.getItem("armlab.launcher-port")).toBe("8791");
  expect(location.hash).toBe("");
});

test("a link that is refused does not change where the device list is", async () => {
  sessionStorage.setItem("armlab.launcher-port", "8790");
  fetch.mockImplementation(async () => json({ error: "no" }, 401));
  location.hash = "#pair=bad&launcher=12345";
  const { start } = await import("./panel");
  await start();
  expect(usePanel.getState().access).toBe("refused");
  expect(sessionStorage.getItem("armlab.launcher-port")).toBe("8790");
});

test("the pose of one arm is not kept for the next, but a status of the same arm keeps it", () => {
  const forget = vi.spyOn(live, "forget");
  receive(status({ generation: 1, sim: true }));
  receive(status({ generation: 1, sim: true, state: "DISCONNECTED" }));
  expect(forget).not.toHaveBeenCalled();
  receive(status({ generation: 2, sim: false }));
  expect(forget.mock.calls).toEqual([[1]]);
});
