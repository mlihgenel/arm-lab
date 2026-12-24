import { expect, test } from "./agent";

test("three episodes from the keyboard, one of them again, then the result", async ({ page, agent }) => {
  const problems: string[] = [];
  page.on("console", (message) => { if (["error", "warning"].includes(message.type())) problems.push(message.text()); });
  page.on("pageerror", (error) => problems.push(error.message));
  await page.goto(agent.link());
  await expect(page.getByText("You have control")).toBeVisible();
  await page.goto(`http://127.0.0.1:${agent.port}/next#/record`);
  const dock = page.getByRole("group", { name: "Controls" });
  await dock.getByRole("button", { name: "Connect" }).click();
  await page.getByLabel("Name").fill("e2e-set");
  await page.getByLabel("Task").fill("Move the cube");
  await page.getByLabel("Episodes").fill("3");
  await page.getByLabel("Length").fill("2");
  await page.getByLabel("Countdown", { exact: true }).fill("1");
  await dock.getByRole("button", { name: "Start recording" }).click();
  await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());

  const start = (number: number) => expect(dock.getByRole("button", { name: `Start episode ${number}` })).toBeEnabled({ timeout: 20_000 });
  const running = () => expect(dock.getByText("Recording", { exact: true })).toBeVisible({ timeout: 10_000 });
  // Every take is played before it is saved; the first one is not good enough.
  let again = true;
  const decide = async (number: number) => {
    const picture = page.getByRole("img", { name: `Episode ${number}, as recorded` });
    await expect(picture).toBeVisible({ timeout: 10_000 });
    const first = await picture.getAttribute("src");
    await expect(picture).not.toHaveAttribute("src", first!);
    await expect(dock.getByRole("button", { name: "Keep" })).toBeEnabled();
    if (again) {
      again = false;
      await page.keyboard.press("ArrowLeft");
      await expect(page.getByText("2 episodes redone")).toBeVisible();
      await start(number);
      await page.keyboard.press("Enter");
      await running();
      await expect(dock.getByRole("button", { name: "Keep" })).toBeEnabled({ timeout: 10_000 });
    }
    await page.keyboard.press("Enter");
  };
  await start(1);
  await page.keyboard.press("Enter");
  await running();
  await page.keyboard.press("ArrowLeft"); // asks, and the question carries its own E-STOP
  await expect(page.getByRole("dialog").getByRole("button", { name: "E-STOP" })).toBeVisible();
  await page.getByRole("button", { name: "Discard and redo" }).click();
  for (const number of [1, 2, 3]) {
    await start(number);
    await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
    await page.keyboard.press("Enter");
    await running();
    await decide(number);
  }
  await expect(page.getByRole("region", { name: "Recorded" })).toContainText("3 episodes in this dataset", { timeout: 20_000 });
  await page.getByRole("button", { name: "Record more" }).click();
  await expect(page.getByLabel("Dataset", { exact: true })).toHaveValue(/.+/);
  expect(problems).toEqual([]);
});

test("Space stops at once while an episode is recorded", async ({ page, agent }) => {
  await page.goto(agent.link());
  await expect(page.getByText("You have control")).toBeVisible();
  await page.goto(`http://127.0.0.1:${agent.port}/next#/record`);
  await page.getByRole("button", { name: "Connect", exact: true }).click();
  await page.getByLabel("Task").fill("Move the cube");
  await page.getByRole("button", { name: "Start recording" }).click();
  await page.getByRole("button", { name: "Start episode 1" }).click({ timeout: 20_000 });
  await page.getByRole("button", { name: "End episode" }).waitFor({ timeout: 10_000 });
  // The most buttons there are: all of them can be pressed at every width, beside the cameras.
  for (const [width, height] of [[1366, 768], [1200, 700], [900, 700]] as const) {
    await page.setViewportSize({ width, height });
    for (const name of ["Redo", "Finish recording", "End episode", "Stop and discard", "E-STOP", "Show 3D view large"]) {
      const target = page.getByRole("button", { name, exact: true });
      await target.click({ trial: true });
      const box = (await target.boundingBox())!;
      expect(box.x + box.width, `${name} at ${width}`).toBeLessThanOrEqual(width);
      expect(box.y + box.height, `${name} at ${width}`).toBeLessThanOrEqual(height);
    }
  }
  await page.keyboard.press("Space");
  await expect(page.getByRole("button", { name: "Unlock" })).toBeVisible();
  await expect(page.getByRole("region", { name: "Recorded" })).toHaveCount(0);
});
