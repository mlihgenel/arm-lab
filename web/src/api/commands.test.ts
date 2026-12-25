import { afterEach, expect, test, vi } from "vitest";
import { ack, json } from "../test/panel";
import { estop, send } from "./commands";

afterEach(() => vi.useRealTimers());
const paths = (fetch: ReturnType<typeof vi.fn>) =>
  fetch.mock.calls.map(([path, init]) => `${init?.method ?? "GET"} ${path}`);

test("estop retries until the agent confirms", async () => {
  const fetch = vi.fn()
    .mockRejectedValueOnce(new TypeError("offline"))
    .mockResolvedValueOnce(json({ type: "error", cmd: "estop", code: "internal", message: "Cut the power." }))
    .mockResolvedValueOnce(ack("estop"));
  vi.stubGlobal("fetch", fetch);
  expect(await estop()).toEqual({ confirmed: true, reason: "" });
  expect(paths(fetch)).toEqual(Array(3).fill("POST /api/estop"));
});

test("estop gives up after three tries and keeps the last reason", async () => {
  const fetch = vi.fn(async () => json({ type: "error", cmd: "estop", code: "internal", message: "Cut the power." }));
  vi.stubGlobal("fetch", fetch);
  expect(await estop()).toEqual({ confirmed: false, reason: "Cut the power." });
  expect(fetch).toHaveBeenCalledTimes(3);
});

test("estop is not confirmed by an answer that is no acknowledgement", async () => {
  vi.stubGlobal("fetch", async () => json({ ok: true }));
  expect((await estop()).confirmed).toBe(false);
});

test("estop does not wait for the status socket", async () => {
  vi.stubGlobal("WebSocket", class { constructor() { throw new Error("no socket"); } });
  vi.stubGlobal("fetch", async () => ack("estop"));
  expect((await estop()).confirmed).toBe(true);
});

test("send never repeats a motion command by itself", async () => {
  vi.useFakeTimers();
  let id = "";
  const fetch = vi.fn(async (path: string, init?: RequestInit) => {
    if (path === "/api/cmd") {
      id = JSON.parse(init!.body as string).request_id;
      throw new TypeError("connection dropped");
    }
    if (fetch.mock.calls.length < 4) return json({ type: "pending", id, cmd: "teleop_start" });
    return ack("teleop_start");
  });
  vi.stubGlobal("fetch", fetch);
  const sent = send("teleop_start");
  await vi.advanceTimersByTimeAsync(3000);
  expect((await sent).type).toBe("ack");
  expect(id).toMatch(/^[0-9a-f]{32}$/);
  const made = paths(fetch);
  expect(made.filter((path) => path.startsWith("POST"))).toEqual(["POST /api/cmd"]);
  expect(made.at(-1)).toBe(`GET /api/cmd/${id}`);
});

test("send reports a refused command with its code", async () => {
  const fetch = vi.fn(async () => json({ type: "error", cmd: "connect", code: "busy", message: "Not now." }, 409));
  vi.stubGlobal("fetch", fetch);
  await expect(send("connect")).rejects.toMatchObject({ code: "busy", message: "Not now." });
  expect(fetch).toHaveBeenCalledTimes(1);
});

test("a command whose result is lost is reported as unknown", async () => {
  vi.useFakeTimers();
  vi.stubGlobal("fetch", async () => { throw new TypeError("offline"); });
  const sent = expect(send("connect")).rejects.toMatchObject({ code: "unknown" });
  await vi.advanceTimersByTimeAsync(25000);
  await sent;
});
