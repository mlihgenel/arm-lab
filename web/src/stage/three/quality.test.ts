import { expect, test } from "vitest";
import { drawnBySoftware, Quality } from "./quality";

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

test("values that come slowly say nothing about how fast it draws", () => {
  const quality = new Quality("auto");
  // The arm's values come 20 times a second: each picture is asked for 50 ms after the one before.
  for (let now = 0; now < 20_000; now += 50) expect(quality.drawn(now, now - 4)).toBe(false);
  expect(quality.level).toBe("high");
  // The same values, but each picture takes 100 ms, so the next one is always waited for.
  let changed = false;
  for (let now = 20_000; now < 24_000; now += 100) changed = quality.drawn(now, now - 95) || changed;
  expect(changed).toBe(true);
});

test("without a graphics card it begins low: the first picture alone would hold the page for seconds", () => {
  expect(new Quality("auto", true).level).toBe("low");
  expect(new Quality("high", true).level).toBe("high"); // chosen by a person
});
test("browsers without a graphics card are known by the name of what draws", () => {
  for (const name of [
    "ANGLE (Google, Vulkan 1.3.0 (SwiftShader Device (LLVM 10.0.0) (0x0000C0DE)), SwiftShader driver)",
    "ANGLE (Microsoft, Microsoft Basic Render Driver Direct3D11 vs_5_0 ps_5_0, D3D11)",
    "llvmpipe (LLVM 15.0.7, 256 bits)", "Apple Software Renderer",
  ]) expect(drawnBySoftware(name), name).toBe(true);
  for (const name of ["ANGLE (Apple, ANGLE Metal Renderer: Apple M2, Unspecified Version)", "Mesa Intel(R) UHD Graphics 620", "V3D 4.2", "NVIDIA Tegra Orin", ""]) {
    expect(drawnBySoftware(name), name).toBe(false);
  }
});
