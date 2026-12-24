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
  await expect(page.getByText("Mock arm: 1 of 1 worked")).toBeVisible();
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

async function newRound(page: Page, tries: number) {
  await page.getByRole("button", { name: "New round" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Name").fill("Practice round");
  await dialog.getByRole("checkbox", { name: /^Practice model/ }).check();
  await dialog.getByLabel("Tries for each model").fill(String(tries));
  await dialog.getByLabel("Time for each try").fill("2");
  await dialog.getByRole("button", { name: "Make the round" }).click();
  await expect(page.getByRole("heading", { name: "Practice round" })).toBeVisible();
}
/** One try: to the start if the arm is not there, and the run until its time is up. */
async function oneTry(page: Page, press: (name: string) => Promise<void>) {
  const dock = page.getByRole("group", { name: "Controls" });
  const next = dock.getByRole("button", { name: /^(Go to start|Start)$/ });
  await expect(next).toBeEnabled({ timeout: 20_000 });
  if ((await next.textContent()) === "Go to start") await press("Go to start");
  const yes = page.getByRole("button", { name: "Yes, move the arm" });
  if (await yes.isVisible()) await yes.click();
  await press("Start");
  if (await yes.isVisible()) await yes.click();
}

test("a round of tries is done, corrected, and reported", async ({ page, agent }) => {
  const problems: string[] = [];
  page.on("console", (message) => { if (["error", "warning"].includes(message.type())) problems.push(message.text()); });
  const { dock, press } = await open(page, agent);
  await newRound(page, 2);
  await expect(dock.getByText("Try 1 of 2")).toBeVisible();
  await oneTry(page, press);
  await expect(dock.getByText("Did it work?")).toBeVisible({ timeout: 15_000 });
  for (const [width, height] of [[1366, 768], [1200, 700], [900, 700]] as const) {
    await page.setViewportSize({ width, height });
    for (const name of ["It worked", "It did not", "E-STOP"]) await page.getByRole("button", { name, exact: true }).click({ trial: true });
  }
  await page.setViewportSize({ width: 1366, height: 768 });
  await press("It did not");
  await page.getByRole("dialog").getByRole("button", { name: "Lost the grip" }).click();
  // A reload keeps the round, and the next try waits for a person.
  await page.reload();
  await expect(page.getByText("You have control")).toBeVisible();
  await expect(dock.getByText("Try 2 of 2")).toBeVisible();
  await page.waitForTimeout(1500);
  await expect(dock.getByText("Try 2 of 2")).toBeVisible();
  await oneTry(page, press);
  await press("It worked");
  await expect(dock.getByText("The round is over.")).toBeVisible();
  await expect(page.getByText("1 of 2 worked (50%)")).toBeVisible();
  await expect(page.getByText("Few tries: treat this as a hint.")).toBeVisible();
  await page.getByRole("button", { name: "Try 1: Lost the grip" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "It worked" }).click();
  await expect(page.getByText("2 of 2 worked (100%)")).toBeVisible();
  const [file] = await Promise.all([page.waitForEvent("download"), page.getByRole("button", { name: "Export CSV" }).click()]);
  expect(file.suggestedFilename()).toMatch(/^round-[0-9a-f]{12}\.csv$/);
  await page.getByRole("link", { name: "Leave the round" }).click();
  await expect(page.getByText("Mock arm: 2 of 2 worked")).toBeVisible();
  await expect(page.getByRole("link", { name: /Practice round.*2 of 2 tries · Over/ })).toBeVisible();
  expect(problems).toEqual([]);
});

test.describe("policy_dies in a round", () => {
  test.use({ fault: "policy_dies" });
  test("a try whose model broke before it moved comes again", async ({ page, agent }) => {
    const { dock, press } = await open(page, agent);
    await newRound(page, 1);
    await oneTry(page, press);
    await expect(dock.getByText(/^The model stopped: ./)).toBeVisible({ timeout: 20_000 });
    await expect(dock.getByText("Try 1 of 1")).toBeVisible();
    await expect(dock.getByRole("button", { name: "Load model" })).toBeEnabled();
    await expect(page.getByText(/0 of 1 tries/)).toBeVisible();
  });
});
