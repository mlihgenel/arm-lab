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
