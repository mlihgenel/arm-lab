import { expect, problemsOf, test } from "./agent";

test("the settings page: sections, this browser, and a device that cannot be changed", async ({ page, agent }) => {
  const problems = problemsOf(page);
  await page.goto(agent.link());
  await page.getByRole("link", { name: "Settings", exact: true }).click();
  await page.getByRole("radio", { name: "Operate" }).click();
  for (const name of ["Storage", "Recording", "Picture", "Training", "Computers", "Arms", "Safety"]) {
    await page.getByRole("navigation", { name: "Sections of the settings" }).getByRole("link", { name }).click();
    await expect(page.getByRole("heading").filter({ hasNotText: "Settings" }).first()).toBeVisible();
    await expect(page.getByText("Reading the settings…")).toHaveCount(0);
    for (const width of [390, 1366]) {
      await page.setViewportSize({ width, height: 800 });
      expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth), `${name} at ${width}`).toBeLessThanOrEqual(0);
    }
  }
  await expect(page.getByRole("button", { name: "E-STOP" })).toBeVisible();
  await page.goto(`http://127.0.0.1:${agent.port}/`);
  await expect(page).toHaveURL(/#\/operate$/);
  expect(problems).toEqual([]);
});

test("AI apps show the key once, record a call and revoke access", async ({ page, agent }) => {
  const problems = problemsOf(page);
  await page.goto(agent.link());
  await page.getByRole("link", { name: "Settings", exact: true }).click();
  const apps = page.getByRole("link", { name: "AI apps", exact: true });
  await apps.click();
  const name = page.getByLabel("Key name");
  await expect(name).toBeEnabled();
  await name.fill("Lab assistant");
  await page.getByRole("radio", { name: "Look and act" }).click();
  await page.getByRole("button", { name: "Make a key" }).click();
  const command = page.locator("code").filter({ hasText: "claude mcp add" });
  await expect(command).toContainText(`ARMLAB_URL=http://127.0.0.1:${agent.port}`);
  const key = /ARMLAB_KEY=(\S+)/.exec(await command.innerText())![1]!;
  const call = () => fetch(`http://127.0.0.1:${agent.port}/api/assistant/call`, {
    method: "POST", headers: { Authorization: `Bearer ${key}`, "Content-Type": "application/json" },
    body: JSON.stringify({ name: "arm_status", arguments: {} }),
  });
  expect((await call()).status).toBe(200);
  await page.setViewportSize({ width: 500, height: 850 });
  await page.getByRole("radio", { name: "Claude Desktop" }).click();
  await expect(page.locator("code").filter({ hasText: "mcpServers" })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
  await page.getByRole("link", { name: "View AI calls" }).click();
  await expect(page.getByText("arm_status", { exact: true })).toBeVisible();
  await page.getByRole("link", { name: "Manage keys" }).click();
  await expect(name).toBeVisible();
  expect(await page.evaluate(secret => document.body.innerText.includes(secret) ||
    JSON.stringify(localStorage).includes(secret), key)).toBe(false);
  await page.getByRole("button", { name: "Delete", exact: true }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Delete", exact: true }).click();
  await expect(page.getByText("No keys yet.")).toBeVisible();
  expect((await call()).status).toBe(401);
  expect(problems).toEqual([]);
});
