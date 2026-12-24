import { expect, test } from "vitest";
import { Quality } from "./quality";

function run(quality: Quality, from: number, seconds: number, step: number) {
  let changes = 0;
  for (let now = from; now <= from + seconds * 1000; now += step) if (quality.drawn(now)) changes++;
  return changes;
}
test("quality steps down after three slow seconds and never up", () => {
  const quality = new Quality("auto");
  expect(quality.level).toBe("high");
  run(quality, 0, 2.5, 60);
  expect(quality.level).toBe("high");
  run(quality, 2520, 1, 60);
  expect(quality.level).toBe("medium");
  run(quality, 10_000, 60, 16);
  expect(quality.level).toBe("medium");
  run(quality, 100_000, 4, 60);
  expect(quality.level).toBe("low");
  expect(run(quality, 200_000, 10, 60)).toBe(0);
});
test("pauses and a steady 30 pictures a second are not slow", () => {
  const quality = new Quality("auto");
  for (let now = 0; now < 60_000; now += 1000) quality.drawn(now);
  run(quality, 100_000, 10, 34);
  expect(quality.level).toBe("high");
});
test("a chosen quality stays", () => {
  const quality = new Quality("high");
  run(quality, 0, 10, 100);
  expect(quality.level).toBe("high");
  expect(new Quality("low").level).toBe("low");
});
