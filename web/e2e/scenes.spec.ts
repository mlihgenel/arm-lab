import { expect, test } from "./agent";

test("a scene is copied and thrown away, and a dialog keeps E-STOP in reach", async ({ page, agent }) => {
  await page.goto(agent.link());
  await page.getByText("You have control").waitFor();
  await page.goto(`http://127.0.0.1:${agent.port}/#/scenes`);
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
  await page.goto(`http://127.0.0.1:${agent.port}/#/scenes`);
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

test("the light and what is made of parts are changed and saved, also on a phone", async ({ page, agent }) => {
  agent.scene("workbench");
  await page.goto(agent.link());
  await page.getByText("You have control").waitFor();
  await page.goto(`http://127.0.0.1:${agent.port}/#/scenes/edit/workbench`);
  const canvas = page.locator("canvas");
  /** Where the mark of the chosen lamp is on the page: the highest orange in the picture. */
  const lampHead = async () => {
    const { x, y, width, height } = (await canvas.boundingBox())!;
    const clip = { x: x + width * 0.3, y: y + 100, width: width * 0.4, height: height - 200 };
    const at = await page.evaluate(async (data) => {
      const image = await createImageBitmap(new Blob([Uint8Array.from(atob(data), (one) => one.charCodeAt(0))]));
      const paint = new OffscreenCanvas(image.width, image.height).getContext("2d")!;
      paint.drawImage(image, 0, 0);
      const { data: pixels } = paint.getImageData(0, 0, image.width, image.height);
      for (let n = 0; n < pixels.length; n += 4) {
        const row = [0, 4, 8, 12, 16, 20].every((next) => pixels[n + next]! > 220 && pixels[n + next + 1]! > 110 && pixels[n + next + 1]! < 175 && pixels[n + next + 2]! < 95);
        if (row) return [(n / 4) % image.width, Math.floor(n / 4 / image.width)] as const;
      }
      return null;
    }, (await page.screenshot({ clip, scale: "css" })).toString("base64"));
    return at && { x: clip.x + at[0] + 3, y: clip.y + at[1] + 12 };
  };
  const bright = async () => {
    const shot = (await canvas.screenshot()).toString("base64");
    return page.evaluate(async (data) => {
      const image = await createImageBitmap(new Blob([Uint8Array.from(atob(data), (one) => one.charCodeAt(0))]));
      const paint = new OffscreenCanvas(image.width, image.height).getContext("2d")!;
      paint.drawImage(image, 0, 0);
      // The middle of the picture: the table with the things on it.
      const { data: pixels } = paint.getImageData(image.width * 0.42, image.height * 0.6, image.width * 0.16, image.height * 0.2);
      return pixels.reduce((sum, value, n) => sum + (n % 4 === 3 ? 0 : value), 0) / (pixels.length * 0.75);
    }, shot);
  };
  const level = page.getByLabel("Brightness");
  await expect(level).toHaveValue("110");
  await expect.poll(bright, { timeout: 15_000 }).toBeGreaterThan(50); // drawn
  const before = await bright();
  await level.fill("30");
  await expect.poll(bright).toBeLessThan(before * 0.7);
  await page.getByRole("button", { name: "Add a lamp" }).click();
  // It is pulled in the view: the mouse takes it by its head, which the view brought into the picture.
  const height = page.getByLabel("Above the table");
  await expect(height).toHaveValue("50");
  await expect.poll(lampHead).not.toBeNull();
  const head = await lampHead();
  await page.mouse.move(head!.x, head!.y);
  await page.mouse.down();
  await page.mouse.move(head!.x, head!.y + 60, { steps: 4 });
  await page.mouse.up();
  await expect(height).not.toHaveValue("50");
  await page.getByRole("switch", { name: "Lamp 4 is on" }).uncheck();
  await expect(page.getByRole("checkbox", { name: "On", exact: true })).not.toBeChecked();
  await page.getByRole("group", { name: "Contents" }).getByRole("button", { name: /^hammer/ }).click();
  await expect(page.getByText(/^Made of 3 parts/)).toBeVisible();
  await page.getByLabel("Longest side").fill("15");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByText("Saved", { exact: true })).toBeVisible(); // the agent took all of it
  await page.setViewportSize({ width: 390, height: 844 });
  await page.reload();
  await expect(level).toHaveValue("30");
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  await level.scrollIntoViewIfNeeded();
  await expect(page.getByRole("switch", { name: "Lamp 4 is on" })).not.toBeChecked();
  await expect(page.getByRole("button", { name: "Add a lamp" })).toBeDisabled();
});
