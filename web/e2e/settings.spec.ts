import { expect, test } from "./agent";

test("the settings page: sections, this browser, and a device that cannot be changed", async ({ page, agent }) => {
  const problems: string[] = [];
  page.on("console", (message) => { if (["error", "warning"].includes(message.type())) problems.push(message.text()); });
  page.on("pageerror", (error) => problems.push(error.message));
  await page.goto(agent.link());
  await page.getByRole("link", { name: "Settings", exact: true }).click();
  await page.getByRole("radio", { name: "Operate" }).click();
  for (const name of ["Storage", "Recording", "Picture", "Training", "Computers", "Device", "Safety"]) {
    await page.getByRole("navigation", { name: "Sections of the settings" }).getByRole("link", { name }).click();
    await expect(page.getByRole("heading").filter({ hasNotText: "Settings" }).first()).toBeVisible();
    await expect(page.getByText("Reading the settings…")).toHaveCount(0);
    for (const width of [390, 1366]) {
      await page.setViewportSize({ width, height: 800 });
      expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth), `${name} at ${width}`).toBeLessThanOrEqual(0);
    }
  }
  await expect(page.getByRole("button", { name: "E-STOP" })).toBeVisible();
  await page.goto(`http://127.0.0.1:${agent.port}/next`);
  await expect(page).toHaveURL(/#\/operate$/);
  expect(problems).toEqual([]);
});
