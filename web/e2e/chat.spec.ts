import type { Page } from "@playwright/test";
import { expect, problemsOf, test, type Agent } from "./agent";

test.use({ assistant: true });
const say = async (page: Page, text: string) => { await page.getByRole("textbox", { name: "Message" }).fill(text); await page.keyboard.press("Enter"); };
const log = (page: Page) => page.getByRole("log");
const stop = (page: Page) => page.getByRole("group", { name: "Details" }).getByRole("button", { name: "Stop", exact: true });
async function open(page: Page, agent: Agent, place = "operate") {
  await page.goto(agent.link());
  await expect(page.getByText("You have control")).toBeVisible();
  await page.goto(`http://127.0.0.1:${agent.port}/#/${place}`);
}
const over = (page: Page) => page.evaluate(() => [document.documentElement.scrollWidth - innerWidth, document.documentElement.scrollHeight - innerHeight]);

test("a message is answered beside the arm, stopped, and survives a crash and a reload", async ({ page, agent }) => {
  const problems = problemsOf(page);
  await open(page, agent);
  await expect(page.getByRole("tab", { name: "Assistant" })).toHaveAttribute("aria-selected", "true");
  await say(page, "LOOK");
  await expect(log(page).getByText("LOOK")).toBeVisible();
  await expect(log(page).getByRole("button", { name: "Looked at the arm" })).toBeVisible({ timeout: 20_000 });
  await expect(log(page).getByText(/^Done/)).toBeVisible();
  await say(page, "LONG");
  await expect(log(page).getByText(/^word word/)).toBeVisible();
  for (const [width, height] of [[1366, 700], [1000, 700], [390, 800]] as const) {
    await page.setViewportSize({ width, height });
    if (width === 1000) await page.getByRole("button", { name: "Show panel" }).click(); // there it covers much of the arm, and is closed first
    await expect.poll(async () => (await over(page))[0], { message: `width ${width}` }).toBeLessThanOrEqual(0);
    if (width > 899) await expect.poll(async () => (await over(page))[1], { message: `height at ${width}` }).toBeLessThanOrEqual(0);
    await expect(page.getByRole("textbox", { name: "Message" })).toBeVisible();
    await page.getByRole("tab", { name: "Controls" }).click({ trial: true }); // nothing lies over it
    await stop(page).click({ trial: true });
    const dock = await page.getByRole("group", { name: "Controls" }).boundingBox(), side = await page.getByRole("group", { name: "Details" }).boundingBox();
    if (width > 899) { const hint = await page.getByText(/^Drag to turn/).boundingBox(); expect(hint!.x + hint!.width, `hint at ${width}`).toBeLessThanOrEqual(side!.x); }
    expect(dock!.x + dock!.width <= side!.x || dock!.y >= side!.y + side!.height || side!.y >= dock!.y + dock!.height, `dock and panel at ${width}`).toBe(true);
  }
  await page.setViewportSize({ width: 1366, height: 768 });
  await stop(page).click();
  await expect(log(page).getByText("You stopped it.")).toBeVisible();
  await say(page, "LONG once more");
  await expect(log(page).getByText(/^word word/)).toHaveCount(2);
  agent.crashAssistant();
  await expect(log(page).getByText("The assistant stopped. The arm and your recordings were not affected.")).toBeVisible();
  await page.setViewportSize({ width: 1366, height: 420 }); // the chat is longer than the window: only the chat scrolls
  await expect.poll(async () => (await over(page))[1]).toBeLessThanOrEqual(0);
  await page.reload();
  await expect(log(page).getByRole("button", { name: "Looked at the arm" })).toBeVisible();
  expect(problems).toEqual([]);
});

test("the card of a paid training only leads to its price", async ({ page, agent }) => {
  agent.trainings();
  const problems = problemsOf(page);
  await open(page, agent);
  await say(page, `TOOL propose_training ${JSON.stringify({ continue_from: "a".repeat(12), steps: 60_000, reason: "The loss was still falling." })}`);
  await expect(log(page).getByText("Paid training")).toBeVisible({ timeout: 20_000 });
  await page.getByRole("tab", { name: "Controls" }).click();
  await expect(page.getByRole("tab", { name: /Assistant.*Waiting for you/ })).toBeVisible();
  await page.getByRole("button", { name: "Hide panel" }).click();
  await page.getByRole("button", { name: "Waiting for you" }).click();
  expect(problems).toEqual([]); // the made-up model is on no Hub, which the form then asks for
  await log(page).getByRole("link", { name: "See the price" }).click();
  await expect(page.getByText(/From the chat: The loss was still falling\./)).toBeVisible();
});

test("a question about a training is written into a new chat and not sent", async ({ page, agent }) => {
  agent.trainings();
  await open(page, agent);
  await expect(page.getByRole("tab", { name: "Assistant" })).toHaveAttribute("aria-selected", "true");
  await page.goto(`http://127.0.0.1:${agent.port}/#/training/run/${"a".repeat(12)}`);
  await page.getByRole("button", { name: "Ask the assistant" }).first().click();
  await expect(page.getByRole("textbox", { name: "Message" })).toHaveValue(/^How did the training .+ go\?$/);
  await expect(page.getByRole("textbox", { name: "Message" })).toBeFocused();
  await expect(log(page).getByText("What should the arm do?")).toBeVisible();
});
