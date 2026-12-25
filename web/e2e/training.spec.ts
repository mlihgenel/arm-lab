import type { Page } from "@playwright/test";
import { expect, test, type Agent } from "./agent";

async function open(page: Page, agent: Agent, hash: string) {
  agent.trainings();
  await page.goto(agent.link());
  await page.getByText("You have control").waitFor();
  await page.goto(`http://127.0.0.1:${agent.port}/next#/${hash}`);
}

test("a training shows its numbers, and two are compared", async ({ page, agent }) => {
  const problems: string[] = [];
  page.on("console", (message) => { if (["error", "warning"].includes(message.type())) problems.push(message.text()); });
  page.on("pageerror", (error) => problems.push(error.message));
  await open(page, agent, "training");
  await page.getByRole("link", { name: "pencil-sim" }).click();
  const loss = page.getByRole("slider", { name: "Loss" });
  await expect(loss).toHaveAttribute("aria-valuetext", /^step 30000: /);
  await expect(page.getByText("The GPU waits for data more than half of the time.")).toBeVisible();
  await loss.hover({ position: { x: 200, y: 100 } });
  await expect(loss).not.toHaveAttribute("aria-valuetext", /^step 30000: /);
  await page.getByRole("combobox", { name: "Second chart" }).selectOption("Gradient size");
  await expect(page.getByRole("figure")).toHaveCount(2);

  await page.getByRole("checkbox", { name: "Compare pencil", exact: true }).check();
  await page.getByRole("checkbox", { name: "Compare pencil-sim" }).check();
  await page.getByRole("button", { name: "Compare 2" }).click();
  await expect(page.locator("path[data-line]")).toHaveCount(2);
  await expect(page.getByRole("table", { name: "On the arm" }).getByRole("row", { name: /Real arm/ })).toContainText("3 of 4");
  await page.getByRole("radio", { name: "Time" }).click();
  await expect(page.getByText("hours since the first number")).toBeVisible();
  expect(problems).toEqual([]);
});

test("Space on a chart stops the arm, and nothing scrolls sideways on a phone", async ({ page, agent }) => {
  await open(page, agent, `training/run/${"a".repeat(12)}`);
  await page.setViewportSize({ width: 390, height: 844 });
  const loss = page.getByRole("slider", { name: "Loss" });
  await loss.focus();
  const stop = page.waitForRequest((request) => request.url().endsWith("/api/estop"));
  await page.keyboard.press("Space");
  await stop;
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
});
