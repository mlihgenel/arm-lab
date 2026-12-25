import { expect, test } from "./agent";

const PAGES = ["home", "operate", "record", "run", "datasets", "training", "scenes", "activity", "diagnostics", "settings"];

test("on a phone no page is wider than the screen, and the menu shows where one is", async ({ page, agent }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(agent.link());
  await expect(page.getByText("In control")).toBeVisible();
  const fits = async (name: string) => {
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth), { message: name }).toBeLessThanOrEqual(390);
  };
  const open = async (name: string) => { await page.evaluate((to) => { location.hash = `#/${to}`; }, name); await page.waitForTimeout(300); };
  await open("record");
  await page.getByRole("button", { name: "Connect", exact: true }).click();
  await page.getByLabel("Task").fill("Move the cube");
  await page.getByRole("button", { name: "Start recording" }).click();
  await page.getByRole("button", { name: "Start episode 1" }).click({ timeout: 20_000 });
  await page.getByRole("button", { name: "End episode" }).click({ timeout: 10_000 });
  await expect(page.getByRole("button", { name: "Keep" })).toBeEnabled({ timeout: 10_000 });
  await fits("a review");
  // The step that saves the episode and the one that ends the recording do not look alike.
  const colour = (name: string) => page.getByRole("button", { name, exact: true }).evaluate((one) => getComputedStyle(one).backgroundColor);
  await expect.poll(async () => (await colour("Keep")) === (await colour("Stop"))).toBe(false);
  await page.getByRole("button", { name: "Keep" }).click();
  await expect(page.getByRole("button", { name: "Start episode 2" })).toBeEnabled({ timeout: 20_000 });
  for (const name of PAGES) {
    await open(name);
    await fits(name);
    const here = (await page.getByRole("navigation", { name: "Pages" }).locator("[aria-current]").boundingBox())!;
    expect(here.x, name).toBeGreaterThanOrEqual(0);
    expect(here.x + here.width, name).toBeLessThanOrEqual(390);
  }
});
