import type { Page } from "@playwright/test";
import { expect, test, type Agent } from "./agent";

async function open(page: Page, agent: Agent) {
  await page.goto(agent.link());
  await expect(page.getByText("You have control")).toBeVisible();
  await page.goto(`http://127.0.0.1:${agent.port}/next#/run`);
  const dock = page.getByRole("group", { name: "Controls" });
  const press = (name: string) => dock.getByRole("button", { name, exact: true }).click({ timeout: 20_000 });
  await press("Load model");
  await press("Connect");
  await press("Go to start");
  await page.getByRole("dialog").getByRole("button", { name: "Yes, move the arm" }).click();
  return { dock, press };
}

test("the practice model runs, is stopped, noted, and runs until the time is up", async ({ page, agent }) => {
  const problems: string[] = [];
  page.on("console", (message) => { if (["error", "warning"].includes(message.type())) problems.push(message.text()); });
  page.on("pageerror", (error) => problems.push(error.message));
  const { dock, press } = await open(page, agent);
  await press("Start");
  await expect(page.getByText(/^\d+\.\d \/ 25 s$/)).toBeVisible({ timeout: 10_000 });
  await press("Stop");
  await expect(dock.getByText(/^Stopped after/)).toBeVisible();
  // The most buttons there are: all of them can be pressed at every width.
  for (const [width, height] of [[1366, 768], [1200, 700], [900, 700]] as const) {
    await page.setViewportSize({ width, height });
    for (const name of ["It worked", "It did not", /^(Go to start|Start)$/, "E-STOP", "Show 3D view large"]) {
      const target = page.getByRole("button", { name, exact: true });
      await target.click({ trial: true });
      const box = (await target.boundingBox())!;
      expect(box.x + box.width, `${name} at ${width}`).toBeLessThanOrEqual(width);
      expect(box.y + box.height, `${name} at ${width}`).toBeLessThanOrEqual(height);
    }
  }
  await page.setViewportSize({ width: 1366, height: 768 });
  await press("It worked");
  await expect(page.getByText("1 of 1 worked")).toBeVisible();
  await page.getByLabel("Time").fill("2");
  // No second question for the same model. Where it was stopped may be the start already.
  await page.waitForTimeout(1000);
  const back = dock.getByRole("button", { name: "Go to start" });
  if (await back.isVisible()) await back.click();
  await press("Start");
  await expect(dock.getByText(/^The time was up after 2 s/)).toBeVisible({ timeout: 15_000 });
  expect(problems).toEqual([]);
});

test("Space stops a running model at once", async ({ page, agent }) => {
  const { dock, press } = await open(page, agent);
  await press("Start");
  await expect(page.getByText(/ \/ 25 s$/)).toBeVisible({ timeout: 10_000 });
  await page.keyboard.press("Space");
  await expect(page.getByRole("button", { name: "Unlock" })).toBeVisible();
  await expect(dock.getByText(/^Emergency stop after/)).toBeVisible();
});

for (const name of ["policy_dies", "policy_hangs", "policy_nan"]) {
  test.describe(name, () => {
    test.use({ fault: name });
    test("a model that breaks is named, and the arm holds", async ({ page, agent }) => {
      const { dock, press } = await open(page, agent);
      await press("Start");
      await expect(dock.getByText(/^The model stopped: ./)).toBeVisible({ timeout: 20_000 });
      await expect(dock.getByText("Holding its position")).toBeVisible();
      await expect(dock.getByRole("button", { name: "Load model" })).toBeEnabled();
    });
  });
}
