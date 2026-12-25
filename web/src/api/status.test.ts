import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { json, status } from "../test/panel";
import { connectStatus } from "./status";

class FakeSocket {
  static OPEN = 1;
  static made: FakeSocket[] = [];
  readyState = 1;
  sent: string[] = [];
  onopen?: () => void;
  onmessage?: (event: { data: unknown }) => void;
  onclose?: () => void;
  onerror?: () => void;
  constructor(readonly url: string, readonly protocols: string[]) { FakeSocket.made.push(this); }
  send(text: string) { this.sent.push(text); }
  close() { this.readyState = 3; this.onclose?.(); }
}
const newest = () => FakeSocket.made.at(-1)!;
const wait = (ms: number) => vi.advanceTimersByTimeAsync(ms);
const handlers = () => ({ onStatus: vi.fn(), onLost: vi.fn(), onRefused: vi.fn(), onRoundTrip: vi.fn() });

beforeEach(() => {
  vi.useFakeTimers();
  FakeSocket.made = [];
  vi.stubGlobal("WebSocket", FakeSocket);
  vi.stubGlobal("fetch", async () => json(status()));
});
afterEach(() => vi.useRealTimers());

test("a heartbeat answers the status, at most every half second", async () => {
  const on = handlers();
  const stop = connectStatus(on);
  const socket = newest();
  expect(socket.url).toMatch(/\/ws$/);
  expect(socket.protocols[0]).toBe("armlab.v1");
  socket.onopen!();
  for (let i = 0; i < 10; i++) {
    await wait(100);
    socket.onmessage!({ data: JSON.stringify(status()) });
  }
  expect(on.onStatus).toHaveBeenCalledTimes(10);
  expect(socket.sent).toEqual(["ping:1", "ping:2", "ping:3"]);
  await wait(40);
  socket.onmessage!({ data: "pong:3" });
  socket.onmessage!({ data: "pong:3" }); // only once
  socket.onmessage!({ data: "pong:99" });
  expect(on.onRoundTrip.mock.calls).toEqual([[40]]);
  socket.onmessage!({ data: "{" });
  expect(on.onStatus).toHaveBeenCalledTimes(10);
  stop();
});

test("status reconnects with the same backoff as before", async () => {
  const on = handlers();
  const stop = connectStatus(on);
  for (const delay of [1000, 2000, 5000, 5000]) {
    const count = FakeSocket.made.length;
    newest().close();
    await wait(delay - 1);
    expect(FakeSocket.made.length).toBe(count);
    await wait(1);
    expect(FakeSocket.made.length).toBe(count + 1);
  }
  newest().onopen!();
  newest().onmessage!({ data: JSON.stringify(status()) }); // a status starts the delays again
  const count = FakeSocket.made.length;
  newest().close();
  await wait(1000);
  expect(FakeSocket.made.length).toBe(count + 1);
  expect(on.onLost).toHaveBeenCalledTimes(5);
  stop();
});

test("a silent socket is given up after six seconds", async () => {
  const on = handlers();
  const stop = connectStatus(on);
  newest().onopen!();
  await wait(5999);
  expect(on.onLost).not.toHaveBeenCalled();
  await wait(1);
  expect(on.onLost).toHaveBeenCalledTimes(1);
  stop();
});

test("a session the agent no longer knows ends the attempts", async () => {
  vi.stubGlobal("fetch", async () => json({ error: "Pair this browser with the agent first." }, 401));
  const on = handlers();
  connectStatus(on);
  newest().close();
  await wait(20000);
  expect(on.onRefused).toHaveBeenCalledTimes(1);
  expect(FakeSocket.made.length).toBe(1);
});

test("after stopping, nothing connects again", async () => {
  const on = handlers();
  const stop = connectStatus(on);
  newest().close();
  stop();
  await wait(20000);
  expect(FakeSocket.made.length).toBe(1);
});

test("a slow way to the agent is measured too: the answer belongs to its own question", async () => {
  const on = handlers();
  const stop = connectStatus(on);
  const socket = newest();
  socket.onopen!();
  for (let i = 0; i < 12; i++) { await wait(100); socket.onmessage!({ data: JSON.stringify(status()) }); }
  socket.onmessage!({ data: "pong:1" });
  expect(on.onRoundTrip.mock.calls).toEqual([[1200]]);
  stop();
});
