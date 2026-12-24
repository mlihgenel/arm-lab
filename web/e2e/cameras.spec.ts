import { expect, test } from "./agent";

test.use({ cameras: ["wrist"] });
test("every camera is live, in a tile and large, and E-STOP stays quick", async ({ page, agent }) => {
  await page.goto(agent.link());
  await page.getByText("You have control").waitFor();
  await page.goto(`http://127.0.0.1:${agent.port}/next#/operate`);
  await page.getByRole("group", { name: "Controls" }).getByRole("button", { name: "Connect" }).click();
  const live = async (name: string) => {
    const canvas = page.locator(`canvas[aria-label*="${name}"]`);
    await expect(canvas).toBeVisible({ timeout: 10_000 });
    const print = () => canvas.evaluate((element: HTMLCanvasElement) => element.toDataURL());
    const before = await print();
    await expect.poll(print).not.toBe(before); // it moves
    return canvas.evaluate((element: HTMLCanvasElement) => element.width);
  };
  await live("front");
  expect(await live("wrist")).toBe(320); // no larger than the tile needs
  await expect(page.getByText(/^\d+ fps$/)).toHaveCount(2);

  await page.getByRole("button", { name: "Show wrist large" }).click();
  await live("wrist");
  await page.getByRole("button", { name: "Grid" }).click();
  await live("front");
  await live("wrist");
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/two-cameras.png` });

  await page.keyboard.press("Space");
  await expect(page.getByRole("button", { name: "Unlock" })).toBeVisible({ timeout: 1000 });
});
