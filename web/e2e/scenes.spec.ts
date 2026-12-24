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

test("a scene is put together with the mouse, saved, and is still there after a reload", async ({ page, agent }) => {
  await page.goto(agent.link());
  await page.getByText("You have control").waitFor();
  await page.goto(`http://127.0.0.1:${agent.port}/next#/scenes`);
  await page.getByRole("button", { name: "New scene" }).click();
  await page.getByRole("button", { name: "Next" }).click();
  await page.getByRole("button", { name: "Next" }).click();
  await page.getByRole("button", { name: "Create" }).click();
  await page.getByRole("button", { name: "Top", exact: true }).click();
  const canvas = page.locator("canvas");
  const box = (await canvas.boundingBox())!;
  // The bin is to the left of the arm: the pointer says where it can be taken.
  const y = box.y + box.height * 0.44;
  let x = box.x + box.width * 0.3;
  await expect(async () => {
    for (x = box.x + box.width * 0.3; x < box.x + box.width * 0.5; x += 12) {
      await page.mouse.move(x, y);
      if (await canvas.evaluate((node) => node.style.cursor) === "move") return;
    }
    throw new Error("nothing to take");
  }).toPass({ timeout: 15_000 });
  await page.mouse.move(x + 14, y);
  await page.mouse.down();
  const left = page.getByLabel("Left", { exact: true });
  await expect(page.getByRole("heading", { name: "Bin" })).toBeVisible();
  const before = Number(await left.inputValue());
  await page.mouse.move(x - 40, y, { steps: 6 });
  await page.mouse.up();
  const after = Number(await left.inputValue());
  expect(after).toBeGreaterThan(before + 1);
  expect((after * 2) % 1).toBe(0); // steps of 5 mm
  await page.reload(); // not saved yet
  await expect(page.getByText("These changes were not saved last time.")).toBeVisible();
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByText("Saved", { exact: true })).toBeVisible();
  await page.getByRole("group", { name: "Contents" }).getByRole("button", { name: /^bin/ }).click();
  await expect(left).toHaveValue(String(after));
  await page.getByRole("button", { name: "All scenes" }).click();
  await expect(page.getByRole("article", { name: "Block in the bin" })).toBeVisible();
});
