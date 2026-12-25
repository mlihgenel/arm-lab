import { expect, test } from "./agent";

test("the diagnostics: every part, a report, and the emergency stop", async ({ page, agent }) => {
  const problems: string[] = [];
  page.on("console", (message) => { if (["error", "warning"].includes(message.type())) problems.push(message.text()); });
  page.on("pageerror", (error) => problems.push(error.message));
  await page.goto(agent.link());
  await expect(page.getByRole("link", { name: "Diagnostics", exact: true })).toBeVisible();
  await page.getByRole("link", { name: "Operate", exact: true }).click();
  await page.getByRole("button", { name: "Connect", exact: true }).first().click();
  await expect(page.getByText("Connected", { exact: true }).first()).toBeVisible();
  await page.getByRole("link", { name: "Diagnostics", exact: true }).click();
  await expect(page.getByText("Everything measured is fine.")).toBeVisible();
  await expect(page.getByRole("figure", { name: "Supply" })).toHaveCount(2);
  for (const name of ["Arms", "Cameras", "Control loop", "Computer", "Connection", "Log"]) {
    await page.setViewportSize({ width: 1366, height: 768 });
    await page.getByRole("navigation", { name: "Parts of the diagnostics" }).getByRole("link", { name }).click();
    await expect(page.getByRole("navigation", { name: "Parts of the diagnostics" }).getByRole("link", { name })).toHaveAttribute("aria-current", "page");
    for (const width of [390, 1366]) {
      await page.setViewportSize({ width, height: 768 });
      await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth - innerWidth), { message: `${name} at ${width}` }).toBeLessThanOrEqual(0);
    }
  }
  await page.getByRole("button", { name: "Copy report" }).click();
  await expect(page.getByRole("textbox", { name: "Report for a helper" })).toHaveValue(/## Versions/);
  await page.keyboard.press("Escape");
  await page.keyboard.press("Space");
  await expect(page.getByRole("button", { name: "Unlock" })).toBeVisible();
  await expect(page.getByRole("listitem").getByText("Emergency stop", { exact: true })).toBeVisible(); // in the log
  expect(problems).toEqual([]);
});
