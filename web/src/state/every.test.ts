import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { every } from "./every";

beforeEach(() => { vi.useFakeTimers(); });
afterEach(() => { vi.useRealTimers(); });

test("a slow answer is waited for: the next question never makes it late", async () => {
  let running = 0;
  let most = 0;
  let answered = 0;
  const stop = every(1000, async () => {
    most = Math.max(most, ++running);
    await new Promise((done) => setTimeout(done, 3500));
    running--;
    answered++;
  });
  await vi.advanceTimersByTimeAsync(20_000);
  expect(most).toBe(1);
  expect(answered).toBe(4);
  stop();
});

test("it goes on after an error, and stops when it is told to, also during a question", async () => {
  let asked = 0;
  const stop = every(1000, async () => {
    asked++;
    await new Promise((_, fail) => setTimeout(() => fail(new Error("net")), 500));
  });
  await vi.advanceTimersByTimeAsync(2700);
  expect(asked).toBe(2);
  stop();
  await vi.advanceTimersByTimeAsync(10_000);
  expect(asked).toBe(2);
});

test("a hidden tab does not ask", async () => {
  const hidden = vi.spyOn(document, "hidden", "get").mockReturnValue(true);
  const ask = vi.fn(async () => {});
  const stop = every(1000, ask);
  await vi.advanceTimersByTimeAsync(3000);
  expect(ask).not.toHaveBeenCalled();
  hidden.mockReturnValue(false);
  await vi.advanceTimersByTimeAsync(1000);
  expect(ask).toHaveBeenCalledOnce();
  stop();
  hidden.mockRestore();
});

test("returning to a hidden tab asks at once without doubling up", async () => {
  const hidden = vi.spyOn(document, "hidden", "get").mockReturnValue(true);
  const ask = vi.fn(async () => {});
  const stop = every(10_000, ask);
  await vi.advanceTimersByTimeAsync(2000);
  expect(ask).not.toHaveBeenCalled();

  hidden.mockReturnValue(false);
  document.dispatchEvent(new Event("visibilitychange"));
  await vi.advanceTimersByTimeAsync(0);
  expect(ask).toHaveBeenCalledTimes(1);

  // The pending 10 s timer was reset, so no second question fires at t=10 s.
  await vi.advanceTimersByTimeAsync(9000);
  expect(ask).toHaveBeenCalledTimes(1);
  await vi.advanceTimersByTimeAsync(1500);
  expect(ask).toHaveBeenCalledTimes(2);

  stop();
  hidden.mockRestore();
});

test("returning while a question is still in flight does not overlap, and stop removes the listener", async () => {
  const hidden = vi.spyOn(document, "hidden", "get").mockReturnValue(false);
  const removeSpy = vi.spyOn(document, "removeEventListener");
  let resolveAsk!: () => void;
  const ask = vi.fn(() => new Promise<void>((done) => { resolveAsk = done; }));
  const stop = every(5000, ask);

  await vi.advanceTimersByTimeAsync(5000);
  expect(ask).toHaveBeenCalledTimes(1);

  // Hide and show while the first question is still waiting for its answer.
  hidden.mockReturnValue(true);
  document.dispatchEvent(new Event("visibilitychange"));
  hidden.mockReturnValue(false);
  document.dispatchEvent(new Event("visibilitychange"));
  expect(ask).toHaveBeenCalledTimes(1);

  resolveAsk();
  await vi.advanceTimersByTimeAsync(0);
  stop();
  expect(removeSpy).toHaveBeenCalledWith("visibilitychange", expect.any(Function));

  // After stop, returning to the tab asks nothing.
  document.dispatchEvent(new Event("visibilitychange"));
  await vi.advanceTimersByTimeAsync(10_000);
  expect(ask).toHaveBeenCalledTimes(1);

  removeSpy.mockRestore();
  hidden.mockRestore();
});
