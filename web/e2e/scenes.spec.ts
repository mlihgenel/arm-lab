import { expect, test } from "./agent";

test("a scene is copied and thrown away, and a dialog keeps E-STOP in reach", async ({ page, agent }) => {
  await page.goto(agent.link());
  await page.getByText("You have control").waitFor();
  await page.goto(`http://127.0.0.1:${agent.port}/next#/scenes`);
  await page.getByRole("article", { name: "Cube", exact: true }).getByRole("button", { name: "Duplicate" }).click();
  const copy = page.getByRole("article", { name: "Cube in the bin copy" });
  await expect(copy).toBeVisible();
  await expect(copy.getByRole("button", { name: "Use" })).toBeDisabled(); // not the simulated arm
  await copy.getByRole("button", { name: "Move to trash" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByRole("button", { name: "E-STOP" })).toBeVisible();
  await dialog.getByRole("button", { name: "Move to trash" }).click();
  await expect(copy).toHaveCount(0);
});
