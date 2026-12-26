import type { Page } from "@playwright/test";
import { expect, problemsOf, test, type Agent } from "./agent";

/** Makes a key in the settings and gives back how an AI app calls a tool with it. */
async function appWithKey(page: Page, agent: Agent) {
  await page.goto(agent.link());
  await expect(page.getByText("You have control")).toBeVisible();
  await page.goto(`http://127.0.0.1:${agent.port}/#/settings/assistant`);
  await page.getByLabel("Key name").fill("Claude");
  await page.getByRole("radio", { name: "Look and act" }).click();
  await page.getByRole("button", { name: "Make a key" }).click();
  const command = page.locator("code").filter({ hasText: "claude mcp add" });
  const key = /ARMLAB_KEY=(\S+)/.exec(await command.innerText())![1]!;
  return async (name: string, args: object = {}) => {
    const answer = await fetch(`http://127.0.0.1:${agent.port}/api/assistant/call`, {
      method: "POST", headers: { Authorization: `Bearer ${key}`, "Content-Type": "application/json" }, body: JSON.stringify({ name, arguments: args }),
    });
    return await answer.json() as { ok: boolean; error?: string; link?: string; result: Record<string, unknown> };
  };
}
const fits = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth - innerWidth);

test.describe("the simulated arm", () => {
  test.use({ fresh: true }); // a computer without arms runs the simulated one
  test("an app moves it only while a person allows it, and Stop ends it", async ({ page, agent }) => {
    const problems = problemsOf(page);
    const call = await appWithKey(page, agent);
    await page.goto(`http://127.0.0.1:${agent.port}/#/operate`);
    const dock = page.getByRole("group", { name: "Controls" });
    const connect = dock.getByRole("button", { name: "Connect", exact: true }), missing = page.getByText("Install simulation support");
    await expect(connect.or(missing).first()).toBeVisible({ timeout: 20_000 });
    test.skip(await missing.isVisible(), "needs MuJoCo");
    await connect.click();
    await expect(dock.getByRole("button", { name: "Start teleop" })).toBeVisible({ timeout: 30_000 });
    expect(await call("sim_pick_place")).toMatchObject({ ok: false, error: expect.stringContaining("No person has allowed this") });
    const choice = page.getByRole("radiogroup", { name: "Let AI apps move the simulated arm" });
    await choice.getByRole("radio", { name: "On" }).click();
    await expect(choice.getByRole("radio", { name: "On" })).toBeChecked();
    const asked = call("sim_pick_place");
    await expect(page.getByText("Claude is moving the simulated arm.").first()).toBeVisible({ timeout: 40_000 });
    for (const width of [390, 1366]) {
      await page.setViewportSize({ width, height: 800 });
      await expect.poll(() => fits(page), { message: `at ${width}` }).toBeLessThanOrEqual(0);
    }
    await dock.getByRole("button", { name: "Stop", exact: true }).click();
    expect((await asked).result).toMatchObject({ ended: "stop" });
    await expect(page.getByText("Claude is moving the simulated arm.")).toHaveCount(0);
    expect((await call("sim_pick_place")).error).toContain("Ask them before the arm moves again");
    await choice.getByRole("radio", { name: "Off" }).click();
    expect((await call("sim_reset")).error).toContain("No person has allowed this");
    expect(problems).toEqual([]);
  });
});

test("a suggestion waits on Home and under Training until a person decides", async ({ page, agent }) => {
  agent.trainings();
  const problems = problemsOf(page);
  const call = await appWithKey(page, agent);
  const reason = "Only 9 of 10 tries worked, and the loss was still falling.";
  const left = await call("propose_training", { continue_from: "a".repeat(12), steps: 60_000, reason });
  expect(left.ok, left.error).toBe(true);
  for (const place of ["home", "training"]) {
    await page.goto(`http://127.0.0.1:${agent.port}/#/${place}`);
    await expect(page.getByText(reason)).toBeVisible();
    await page.getByRole("link", { name: "Review it" }).click({ trial: true }); // nothing lies over it
    if (place === "home") { // and the drawn arm has its place above it
      const [note, card] = [page.getByText("Only the drawing moves."), page.getByRole("heading", { name: "Suggestions from AI apps" })];
      await expect.poll(async () => (await card.boundingBox())!.y - (await note.boundingBox())!.y).toBeGreaterThan(20);
    }
    for (const width of [390, 1366]) {
      await page.setViewportSize({ width, height: 800 });
      await expect.poll(() => fits(page), { message: `${place} at ${width}` }).toBeLessThanOrEqual(0);
    }
  }
  const review = page.getByRole("link", { name: "Review it" });
  expect(await review.getAttribute("href")).toBe(left.link!.slice(1));
  await page.getByRole("button", { name: "Dismiss" }).click();
  await expect(page.getByText(reason)).toHaveCount(0);
  await page.reload();
  await expect(page.getByRole("button", { name: "New training" }).first()).toBeVisible();
  await expect(page.getByText(reason)).toHaveCount(0);
  expect(problems).toEqual([]);
});
