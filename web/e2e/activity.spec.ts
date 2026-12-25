import { expect, test } from "./agent";

test("activity: jobs, log, guidance after a crash, history, phone width, and E-STOP", async ({ page, agent }) => {
  const problems: string[] = [];
  page.on("console", (message) => { if (["error", "warning"].includes(message.type())) problems.push(message.text()); });
  page.on("pageerror", (error) => problems.push(error.message));

  agent.job({
    id: "aaaaaaaaaaaa",
    kind: "sim_generate",
    dataset: "sim-box",
    params: {},
    state: "lost",
    progress: 0.5,
    phase: null,
    message: "the job process ended unexpectedly",
    pid: null,
    process_started: null,
    result: null,
    created_at: "2026-12-25T10:00:00",
    started_at: "2026-12-25T10:00:01",
    finished_at: "2026-12-25T10:00:10",
  }, "saved 3 episodes\n");

  agent.job({
    id: "bbbbbbbbbbbb",
    kind: "hub_push",
    dataset: "pencil",
    params: { dataset_id: "d1" },
    state: "done",
    progress: 1,
    phase: null,
    message: null,
    pid: null,
    process_started: null,
    result: { revision: "abcdef1234567890abcdef1234567890abcdef12" },
    created_at: "2026-12-25T10:05:00",
    started_at: "2026-12-25T10:05:01",
    finished_at: "2026-12-25T10:05:20",
  }, "uploaded 12 files\n");

  await page.goto(agent.link());
  await expect(page.getByRole("link", { name: "Activity", exact: true })).toBeVisible();

  await page.getByRole("link", { name: "Operate", exact: true }).click();
  await page.getByRole("button", { name: "Connect", exact: true }).first().click();
  await expect(page.getByText("Connected", { exact: true }).first()).toBeVisible();

  await page.getByRole("link", { name: "Activity", exact: true }).click();
  await expect(page.getByRole("link", { name: /pencil/i })).toBeVisible();
  await expect(page.getByText("uploaded 12 files")).toBeVisible();
  await expect(page.getByText("abcdef1")).toBeVisible();

  await page.getByRole("link", { name: /sim-box/i }).click();
  await expect(page.getByText("saved 3 episodes")).toBeVisible();
  await expect(page.getByText(/armlab dataset repair/i)).toBeVisible();

  for (const width of [390, 1366]) {
    await page.setViewportSize({ width, height: 844 });
    await expect.poll(
      () => page.evaluate(() => document.documentElement.scrollWidth - innerWidth),
      { message: `jobs at ${width}` },
    ).toBeLessThanOrEqual(0);
  }

  await page.getByRole("radio", { name: "History" }).click();
  await expect(page.getByText(/not a permanent audit log/i)).toBeVisible();
  await expect(page.getByText("Command: connect")).toBeVisible();

  for (const width of [390, 1366]) {
    await page.setViewportSize({ width, height: 844 });
    await expect.poll(
      () => page.evaluate(() => document.documentElement.scrollWidth - innerWidth),
      { message: `history at ${width}` },
    ).toBeLessThanOrEqual(0);
  }

  await page.keyboard.press("Space");
  await expect(page.getByRole("button", { name: "Unlock" })).toBeVisible();
  await expect(page.getByRole("cell", { name: "Emergency stop" })).toBeVisible();
  expect(problems).toEqual([]);
});
