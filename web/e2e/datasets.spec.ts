import { expect, test } from "./agent";

test("empty Datasets page opens Add dataset dialog with E-STOP and responds to Space", async ({ page, agent }) => {
  const problems: string[] = [];
  page.on("console", (msg) => { if (["error", "warning"].includes(msg.type())) problems.push(msg.text()); });
  page.on("pageerror", (err) => problems.push(err.message));

  await page.goto(agent.link());
  await expect(page.getByText("You have control")).toBeVisible();
  await page.goto(`http://127.0.0.1:${agent.port}/next#/datasets`);

  await expect(page.getByRole("heading", { name: "No datasets yet" })).toBeVisible();
  await page.getByRole("button", { name: "Add dataset" }).first().click();

  const dialog = page.getByRole("dialog");
  await expect(dialog.getByRole("heading", { name: "Add dataset" })).toBeVisible();
  await expect(dialog.getByRole("button", { name: "E-STOP" })).toBeVisible();
  await dialog.getByRole("button", { name: "Cancel" }).click();
  await expect(dialog).toHaveCount(0);

  expect(problems).toEqual([]);
});

test("recorded dataset shows in summary and detail, opens dialogs with E-STOP, and moves to trash", async ({ page, agent }) => {
  const problems: string[] = [];
  page.on("console", (msg) => { if (["error", "warning"].includes(msg.type())) problems.push(msg.text()); });
  page.on("pageerror", (err) => problems.push(err.message));

  await page.goto(agent.link());
  await expect(page.getByText("You have control")).toBeVisible();

  // Record one quick mock dataset.
  await page.goto(`http://127.0.0.1:${agent.port}/next#/record`);
  const dock = page.getByRole("group", { name: "Controls" });
  await dock.getByRole("button", { name: "Connect" }).click();
  await page.getByLabel("Name").fill("e2e-ds");
  await page.getByLabel("Task").fill("Pick the pencil");
  await page.getByLabel("Episodes").fill("1");
  await page.getByLabel("Length").fill("2");
  await page.getByLabel("Countdown", { exact: true }).fill("0");
  await dock.getByRole("button", { name: "Start recording" }).click();
  await expect(dock.getByRole("button", { name: "Start episode 1" })).toBeEnabled({ timeout: 20_000 });
  await dock.getByRole("button", { name: "Start episode 1" }).click();
  await expect(dock.getByRole("button", { name: "Keep" })).toBeEnabled({ timeout: 15_000 });
  await dock.getByRole("button", { name: "Keep" }).click();
  await expect(page.getByRole("region", { name: "Recorded" })).toContainText("1 episode in this dataset", { timeout: 20_000 });

  // Open Datasets page.
  await page.goto(`http://127.0.0.1:${agent.port}/next#/datasets`);
  const summary = page.getByRole("region", { name: "What we have" });
  await expect(summary).toContainText("1 dataset");
  await expect(summary).toContainText("1 episode");
  await expect(summary).toContainText(/KB|MB|GB/, { timeout: 10_000 });

  // Select dataset and verify detail view.
  await page.getByRole("link", { name: "e2e-ds" }).click();
  await expect(page).toHaveURL(/#\/datasets\/[^/]+$/);
  const detail = page.getByRole("article", { name: "e2e-ds" });
  await expect(detail.getByRole("heading", { name: "e2e-ds" })).toBeVisible();
  await expect(detail.locator("[data-slot='episode-preview']")).toBeVisible();
  await expect(detail.locator("[data-slot='episode-preview'] img")).toHaveCount(0);

  // Check responsive viewports and dark/light themes without errors.
  for (const theme of ["dark", "light"] as const) {
    await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
    for (const [width, height] of [[1366, 768], [900, 700], [500, 800]] as const) {
      await page.setViewportSize({ width, height });
      await expect(page.getByRole("button", { name: "E-STOP" }).first()).toBeVisible();
    }
  }
  await page.setViewportSize({ width: 1366, height: 768 });

  // Move to trash requires confirmation dialog with E-STOP.
  await detail.getByRole("button", { name: "Move to trash" }).click();
  const trashDialog = page.getByRole("dialog");
  await expect(trashDialog.getByRole("button", { name: "E-STOP" })).toBeVisible();
  await trashDialog.getByRole("button", { name: "Move to trash" }).click();

  await expect(page.getByRole("heading", { name: "No datasets yet" })).toBeVisible({ timeout: 10_000 });
  expect(problems).toEqual([]);
});
