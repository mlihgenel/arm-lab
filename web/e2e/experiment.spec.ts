import { expect, problemsOf, test } from "./agent";

test.use({ assistant: true, fresh: true });
const PLAN = { goal: "Put the red cube in the tray", scene: "cube", places: 10, wanted: 8, episodes: 40, trainings: 1 };

test("an experiment goes on by itself from the plan to a training that waits for its price", async ({ page, agent }) => {
  test.skip(!agent.simulates(), "needs MuJoCo");
  test.setTimeout(240_000); // it makes a real episode in the simulation
  const problems = problemsOf(page), log = page.getByRole("log"), one = page.getByRole("article", { name: PLAN.goal });
  await page.goto(agent.link());
  await expect(page.getByText("You have control")).toBeVisible();
  await page.goto(`http://127.0.0.1:${agent.port}/#/operate`);
  await page.getByRole("textbox", { name: "Message" }).fill(`TOOL experiment_propose ${JSON.stringify(PLAN)}`);
  await page.keyboard.press("Enter");
  await expect(log.getByText("works at 8 of 10 places")).toBeVisible({ timeout: 20_000 });
  const warned = log.getByRole("list", { name: "Good to know first" });
  await expect(warned.getByText(/^This plan makes at most 40 episodes\. That may be too few/)).toBeVisible();
  for (const scheme of ["dark", "light"] as const) {
    await page.emulateMedia({ colorScheme: scheme });
    if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/plan-${scheme}.png` });
  }
  await log.getByRole("button", { name: "Start the experiment" }).click();
  await expect(log.getByText(/^Experiment: you started it/)).toBeVisible({ timeout: 20_000 }); // it woke up, and its chat is followed

  await page.goto(`http://127.0.0.1:${agent.port}/#/training/experiments`);
  await expect(one.getByRole("heading", { name: "1. Make 1 episode" })).toBeVisible({ timeout: 20_000 });
  await expect(one.getByRole("heading", { name: "2. Train a model" })).toBeVisible({ timeout: 180_000 });
  await expect(one.getByText(/^1 episode was kept, from \d+ tr(y|ies)\.$/)).toBeVisible();
  await expect(one.getByText("20,000 steps. Nothing starts before you approve the price.")).toBeVisible();
  await expect(one.getByRole("link", { name: "See the price" })).toBeVisible();
  for (const scheme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme: scheme });
    for (const width of [1366, 390]) {
      await page.setViewportSize({ width, height: 800 });
      await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth - innerWidth), { message: `${scheme} at ${width}` }).toBeLessThanOrEqual(0);
      if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/waits-${scheme}-${width}.png`, fullPage: true });
    }
  }
  await page.setViewportSize({ width: 1366, height: 800 });

  await one.getByRole("button", { name: "Pause", exact: true }).click();
  await expect(one.getByText(/^You paused it\./)).toBeVisible();
  await expect(one.getByRole("link", { name: "See the price" })).toHaveCount(0); // nothing can be paid for now
  await one.getByRole("button", { name: "Go on", exact: true }).click();
  await one.getByRole("button", { name: "Not now", exact: true }).click();
  await expect(one.getByText("Goal not reached")).toBeVisible({ timeout: 20_000 });
  await expect(one.getByText("No model was tested at the 50 last places.")).toBeVisible();
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/over.png`, fullPage: true });
  expect(problems).toEqual([]);
});

test("an E-STOP pauses an experiment that sleeps, and a person lets it go on", async ({ page, agent }) => {
  test.skip(!agent.simulates(), "needs MuJoCo");
  test.setTimeout(120_000);
  const one = page.getByRole("article", { name: PLAN.goal });
  await page.goto(agent.link());
  await expect(page.getByText("You have control")).toBeVisible();
  await page.goto(`http://127.0.0.1:${agent.port}/#/operate`);
  await page.getByRole("textbox", { name: "Message" }).fill(`TOOL experiment_propose ${JSON.stringify(PLAN)}`);
  await page.keyboard.press("Enter");
  await page.getByRole("log").getByRole("button", { name: "Start the experiment" }).click({ timeout: 20_000 });
  await page.goto(`http://127.0.0.1:${agent.port}/#/training/experiments`);
  await expect(one.getByText("Working on a step")).toBeVisible({ timeout: 20_000 });
  await page.getByRole("button", { name: /E-STOP/ }).click();
  await expect(one.getByText(/^You pressed E-STOP\./)).toBeVisible({ timeout: 20_000 });
  await one.getByRole("button", { name: "Go on", exact: true }).click();
  await expect(one.getByText(/^You pressed E-STOP\./)).toHaveCount(0);
  await one.getByRole("button", { name: "End it", exact: true }).click();
  await page.getByRole("dialog").getByRole("button", { name: "End it", exact: true }).click();
  await expect(one.getByText("You ended it")).toBeVisible();
  // The job goes on without the experiment, until a person cancels it.
  await one.getByRole("link", { name: "Open it" }).click();
  await page.getByRole("button", { name: "Cancel job" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Cancel job" }).click();
  await expect(page.getByText("Cancelled").first()).toBeVisible({ timeout: 30_000 });
});
