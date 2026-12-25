import { expect, test } from "./agent";

test("the panel opens on Home, with one next step that leads to its page", async ({ page, agent }) => {
  const problems: string[] = [];
  page.on("console", (message) => { if (["error", "warning"].includes(message.type())) problems.push(message.text()); });
  page.on("pageerror", (error) => problems.push(error.message));
  await page.goto(agent.link());
  const next = page.getByRole("region", { name: "Next step" });
  await expect(next.getByRole("heading", { name: "Move the arm" })).toBeVisible();
  await expect(page.getByText("Nothing recorded yet.")).toBeVisible();
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
  const stop = page.waitForRequest((request) => request.url().endsWith("/api/estop"));
  await next.getByRole("link").focus();
  await page.keyboard.press("Space");
  await stop;
  await next.getByRole("link", { name: "Open Operate" }).click();
  await expect(page).toHaveURL(/#\/operate$/);
  expect(problems).toEqual([]);
});

test("trainings and their tries are counted", async ({ page, agent }) => {
  agent.trainings();
  await page.goto(agent.link());
  await expect(page.getByText("2 models")).toBeVisible();
  await expect(page.getByText("Real arm: 3 of 4 tries worked")).toBeVisible();
  await expect(page.getByRole("link", { name: "pencil-sim" })).toBeVisible();
});

test("a second tab that opens while the arm follows the leader shows Operate", async ({ page, agent, context }) => {
  await page.goto(agent.link());
  await page.goto(`http://127.0.0.1:${agent.port}/#/operate`);
  await page.getByRole("button", { name: "Connect", exact: true }).click();
  await page.getByRole("button", { name: "Start teleop" }).click();
  await expect(page.getByRole("button", { name: "Stop", exact: true }).first()).toBeVisible();
  const other = await context.newPage();
  await other.goto(agent.link());
  await expect(other).toHaveURL(/#\/operate$/);
});

test("Back to the Home that was seen first leads to Home, also when the arm works by then", async ({ page, agent }) => {
  await page.goto(agent.link());
  await expect(page).toHaveURL(/#\/home$/);
  await page.getByRole("link", { name: "Operate", exact: true }).click();
  await page.getByRole("button", { name: "Connect", exact: true }).click();
  await page.getByRole("button", { name: "Start teleop" }).click();
  await expect(page.getByRole("button", { name: "Stop", exact: true }).first()).toBeVisible();
  await page.goBack();
  await expect(page.getByRole("heading", { name: "The arm follows the leader" })).toBeVisible();
  await expect(page).toHaveURL(/#\/home$/);
});

test("the arm on Home covers nothing, lets the page scroll, and leaves the view of Operate as it was", async ({ page, agent }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await page.goto(agent.link());
  await page.getByRole("link", { name: "Operate", exact: true }).click();
  const canvas = page.locator("canvas").first();
  await expect(canvas).toBeVisible();
  await page.getByRole("button", { name: "Side", exact: true }).click();
  await page.waitForTimeout(500);
  const arm = () => page.screenshot({ clip: { x: 360, y: 220, width: 560, height: 340 } }); // no button is there
  const before = await arm();
  await page.getByRole("link", { name: "Home", exact: true }).click();
  await expect(page.getByRole("img", { name: "The arm" }).locator("canvas")).toBeVisible();
  for (const [width, height] of [[1366, 768], [1000, 500], [390, 844]] as const) {
    await page.setViewportSize({ width, height });
    await page.getByRole("link", { name: "Open Operate" }).click({ trial: true });
    expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth), `${width}`).toBeLessThanOrEqual(0);
  }
  await page.mouse.move(195, 480);
  await page.mouse.wheel(0, 300);
  await expect.poll(() => page.evaluate(() => scrollY)).toBeGreaterThan(100);
  await page.setViewportSize({ width: 1366, height: 768 });
  await page.getByRole("link", { name: "Open Operate" }).click();
  await expect(canvas).toBeVisible();
  await expect.poll(async () => (await arm()).equals(before)).toBe(true);
});
