// How long from the key press until the agent has latched the stop, in both panels, with the arm
// connected and the camera shown. Not part of CI: MEASURE=1 npx playwright test estop-latency --workers=1
// Run it on another version with PYTHONPATH=<its folder> ("simulated arm" needs no assistant).
import { spawn } from "node:child_process";
import { availableParallelism, loadavg } from "node:os";
import type { Page } from "@playwright/test";
import { expect, test } from "./agent";

test.skip(!process.env.MEASURE, "a measurement, not a check");
const ROUNDS = 10;

/** From now on the page notes the time from the key press to the confirmed answer, read. */
const watch = (page: Page) => page.evaluate(() => {
  const w = window as unknown as { took: number[] };
  w.took = [];
  const real = window.fetch;
  let pressed = 0;
  window.addEventListener("keydown", (event) => { if (event.code === "Space") pressed = performance.now(); }, true);
  window.fetch = async (input, init) => {
    const answer = await real(input, init);
    if (String(input).endsWith("/api/estop") && answer.ok) w.took.push(performance.now() - pressed);
    return answer;
  };
});
const times = (page: Page) => page.evaluate(() => (window as unknown as { took: number[] }).took);
async function press(page: Page, round: number) {
  await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur()); // Space in a text is a space
  await page.keyboard.press("Space");
  await expect.poll(async () => (await times(page)).length, { timeout: 12_000 }).toBe(round);
}
async function say(name: string, page: Page) {
  const took = (await times(page)).sort((a, b) => a - b);
  console.log(`${name}: median ${took[Math.floor(took.length / 2)]!.toFixed(1)} ms, worst ${took.at(-1)!.toFixed(1)} ms (${took.length})`);
}
/** One process for each processor that only counts, for a minute at most. */
function load() {
  const all = Array.from({ length: availableParallelism() }, () =>
    spawn(process.execPath, ["-e", "const end = Date.now() + 60000; while (Date.now() < end);"], { stdio: "ignore" }));
  return () => {
    const ended = all.filter((one) => one.exitCode !== null).length;
    all.forEach((one) => one.kill("SIGKILL"));
    expect(ended, "of the load ended too early").toBe(0);
    expect(loadavg()[0], "the processors were busy").toBeGreaterThan(availableParallelism() / 4);
  };
}

for (const panel of ["current", "new"] as const) {
  for (const count of [1, 6]) {
    test(`${panel} panel, ${count} tab(s)`, async ({ context, agent }) => {
      const tabs = [];
      for (let i = 0; i < count; i++) {
        const page = await context.newPage();
        await page.goto(agent.link(panel === "new" ? "/" : "/old"));
        await page.waitForTimeout(500);
        tabs.push(page);
      }
      const last = tabs.at(-1)!;
      for (const page of tabs) await page.goto(`http://127.0.0.1:${agent.port}${panel === "new" ? "/#/operate" : "/old#/control"}`);
      const first = tabs[0]!; // this one has control
      await first.getByRole("button", { name: "Connect", exact: true }).click();
      await last.waitForTimeout(2500); // connected, pictures and joints arrive
      await watch(last);
      for (let i = 1; i <= ROUNDS; i++) {
        await press(last, i);
        await first.getByRole("button", { name: "Unlock", exact: true }).click();
        await expect(last.getByRole("button", { name: "Unlock", exact: true })).toBeHidden();
      }
      await say(`${panel}, ${count} tab(s)`, last);
    });
  }
}

test.describe("simulated arm", () => {
  test.use({ fresh: true });
  for (const busy of [false, true]) {
    test(busy ? "every processor busy" : "quiet", async ({ page, agent }) => {
      test.skip(!agent.simulates(), "needs MuJoCo");
      await page.goto(agent.link());
      await page.goto(`http://127.0.0.1:${agent.port}/#/operate`);
      await page.getByRole("button", { name: "Connect", exact: true }).click();
      await page.waitForTimeout(2500);
      await watch(page);
      const stop = busy ? load() : () => {};
      try {
        for (let i = 1; i <= ROUNDS; i++) {
          await page.waitForTimeout(500);
          await press(page, i);
          await page.getByRole("button", { name: "Unlock", exact: true }).click();
          await expect(page.getByRole("button", { name: "Unlock", exact: true })).toBeHidden();
        }
      } finally { stop(); }
      await say(`simulated arm, ${busy ? "every processor busy" : "quiet"}`, page);
    });
  }
});

test.describe("assistant", () => {
  test.use({ fresh: true, assistant: true });
  test.setTimeout(150_000);

  for (const busy of [false, true]) {
    test(`at work with the arm connected${busy ? ", every processor busy" : ""}`, async ({ page, agent }) => {
      test.skip(!agent.simulates(), "needs MuJoCo");
      await page.goto(agent.link());
      await page.goto(`http://127.0.0.1:${agent.port}/#/operate`);
      await page.getByRole("button", { name: "Connect", exact: true }).click();
      await page.waitForTimeout(2500);
      await watch(page);
      const stop = busy ? load() : () => {};
      try {
        for (let i = 1; i <= ROUNDS; i++) {
          await page.getByRole("textbox", { name: "Message" }).fill("LONG"); // it writes for some 10 seconds
          await page.getByRole("button", { name: "Send", exact: true }).click(); // as soon as the last one is over
          const works = page.getByRole("group", { name: "Details" }).getByRole("button", { name: "Stop", exact: true }); // the one of the chat
          await expect(works).toBeVisible({ timeout: 15_000 });
          await page.waitForTimeout(700);
          expect(await works.isVisible(), "it still works").toBe(true);
          await press(page, i);
          await expect(works, "E-STOP ends its work").toBeHidden();
          await page.getByRole("button", { name: "Unlock", exact: true }).click();
          await expect(page.getByRole("button", { name: "Unlock", exact: true })).toBeHidden();
        }
      } finally { stop(); }
      await say(`assistant at work${busy ? ", every processor busy" : ""}`, page);
    });
  }

  test("an experiment makes episodes", async ({ page, agent }) => {
    test.skip(!agent.simulates(), "needs MuJoCo");
    const plan = { goal: "Measure", scene: "cube", places: 10, wanted: 8, episodes: 40, trainings: 1 };
    await page.goto(agent.link());
    await page.goto(`http://127.0.0.1:${agent.port}/#/operate`);
    await page.getByRole("textbox", { name: "Message" }).fill(`TOOL experiment_propose ${JSON.stringify(plan)}`);
    await page.keyboard.press("Enter");
    await page.getByRole("log").getByRole("button", { name: "Start the experiment" }).click({ timeout: 20_000 });
    await page.goto(`http://127.0.0.1:${agent.port}/#/training/experiments`);
    const one = page.getByRole("article", { name: plan.goal });
    await expect(one.getByRole("heading", { name: "1. Make 1 episode" })).toBeVisible({ timeout: 20_000 });
    await page.waitForTimeout(3000); // its process has started
    await watch(page);
    for (let i = 1; i <= ROUNDS; i++) {
      await press(page, i);
      if (i === 1) await expect(one.getByText(/^You pressed E-STOP\./)).toBeVisible();
      await page.waitForTimeout(500);
    }
    await say("an experiment makes episodes", page);
  });
});
