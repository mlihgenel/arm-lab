import type { Locator } from "@playwright/test";
import { expect, test } from "./agent";

test("the panel opens on Home, with one next step that leads to its page", async ({ page, agent }) => {
  const problems: string[] = [];
  page.on("console", (message) => { if (["error", "warning"].includes(message.type())) problems.push(message.text()); });
  page.on("pageerror", (error) => problems.push(error.message));
  await page.goto(agent.link());
  const next = page.getByRole("region", { name: "Next step" });
  await expect(next.getByRole("heading", { name: "Move the simulated arm" })).toBeVisible(); // no arms are set up
  await expect(page.getByText("Nothing recorded yet.")).toBeVisible();
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
  const stop = page.waitForRequest((request) => request.url().endsWith("/api/estop"));
  await next.getByRole("link", { name: "Open Operate" }).focus();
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
  await expect(page.getByRole("img", { name: /^The arm/ }).locator("canvas")).toBeVisible();
  for (const [width, height] of [[1366, 768], [1000, 500], [390, 844]] as const) {
    await page.setViewportSize({ width, height });
    await page.getByRole("link", { name: "Open Operate" }).click({ trial: true });
    expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth), `${width}`).toBeLessThanOrEqual(0);
  }
  await page.mouse.move(195, 440);
  await page.mouse.wheel(0, 300);
  await expect.poll(() => page.evaluate(() => scrollY)).toBeGreaterThan(100);
  await page.setViewportSize({ width: 1366, height: 768 });
  await page.getByRole("link", { name: "Open Operate" }).click();
  await expect(canvas).toBeVisible();
  await expect.poll(async () => (await arm()).equals(before)).toBe(true);
});

test("the drawn arm moves by itself, on a button and with the mouse, and a connected real one does not", async ({ page, agent }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  const sent: string[] = [];
  page.on("request", (request) => { if (request.method() === "POST") sent.push(request.url()); });
  await page.goto(agent.link());
  const wave = page.getByRole("button", { name: "Wave", exact: true });
  await expect(wave).toBeVisible();
  const arm = () => page.screenshot({ clip: { x: 600, y: 80, width: 560, height: 400 } });
  const moves = async (ms = 400) => { const before = await arm(); await page.waitForTimeout(ms); return !(await arm()).equals(before); };
  expect(await moves(1500)).toBe(true);
  await page.getByRole("button", { name: "Stand still" }).click();
  await page.waitForTimeout(200);
  expect(await moves()).toBe(false);
  const asked = sent.length;
  await wave.click();
  expect(await moves()).toBe(true);
  await expect.poll(() => moves(300), { timeout: 10_000 }).toBe(false);
  const before = await arm();
  await page.mouse.move(850, 300);
  await page.mouse.down();
  await page.mouse.move(950, 300, { steps: 4 });
  await page.mouse.up();
  await page.waitForTimeout(200);
  expect((await arm()).equals(before)).toBe(false);
  expect(sent.length).toBe(asked);
  await page.getByRole("link", { name: "Open Operate" }).click();
  await page.getByRole("button", { name: "Connect", exact: true }).click();
  await expect(page.getByRole("button", { name: "Start teleop" })).toBeEnabled();
  await page.getByRole("link", { name: "Home", exact: true }).click();
  const note = page.getByText("The arm as it stands now.");
  await expect(note).toBeVisible();
  await expect(wave).toHaveCount(0);
  const [words, cards] = [(await note.boundingBox())!, (await page.locator("[class*=cards]").boundingBox())!];
  expect(words.x + words.width).toBeLessThanOrEqual(1366);
  expect(words.y + words.height).toBeLessThanOrEqual(cards.y);
  if (process.env.LOOK) await page.screenshot({ path: process.env.LOOK });
});

test("warnings above Home take their room from the arm: it stands between them and the cards", async ({ page, agent }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await page.goto(agent.link());
  const buttons = page.getByRole("group", { name: "Let the drawn arm move" });
  await expect(buttons).toBeVisible();
  await page.evaluate(() => { // as high as three warnings
    document.querySelector<HTMLElement>("[class*=banners]")!.append(Object.assign(document.createElement("div"), { style: "flex: none; height: 180px" }));
  });
  const offCentre = async () => {
    const box = async (what: Locator) => (await what.boundingBox())!;
    const [mine, note, above, below] = [await box(buttons), await box(page.getByText("Only the drawing moves.")), await box(page.locator("[class*=banners]")), await box(page.locator("[class*=cards]"))];
    return Math.abs((mine.y + note.y + note.height) / 2 - (above.y + above.height + below.y) / 2);
  };
  await expect.poll(offCentre).toBeLessThan(16);
  await page.setViewportSize({ width: 1000, height: 500 });
  const seen = () => page.evaluate(() => { // nothing of the stage lies over them
    const box = document.querySelector("[class*=banners]")!;
    const { left, top, width } = box.getBoundingClientRect();
    return box.contains(document.elementFromPoint(left + width / 2, top + 60));
  });
  await expect.poll(seen).toBe(true);
});

test("in a low window the buttons beside the arm stay clear of the top bar and the cards", async ({ page, agent }) => {
  await page.setViewportSize({ width: 1000, height: 500 });
  await page.goto(agent.link());
  const box = async (what: Locator) => (await what.boundingBox())!;
  await expect(page.getByRole("button", { name: "Wave", exact: true })).toBeVisible();
  const free = async () => {
    const [buttons, note, stop, cards] = [await box(page.getByRole("group", { name: "Let the drawn arm move" })), await box(page.getByText("Only the drawing moves.")), await box(page.getByRole("button", { name: "E-STOP" })), await box(page.locator("[class*=cards]"))];
    return Math.min(buttons.y - stop.y - stop.height, cards.y - note.y - note.height);
  };
  await expect.poll(free).toBeGreaterThanOrEqual(8);
});

test.describe("with the simulated arm", () => {
  test.use({ fresh: true });
  test("the drawing on Home goes on, and keeps its buttons, while the arm is connected", async ({ page, agent }) => {
    await page.setViewportSize({ width: 1366, height: 768 });
    await page.goto(agent.link());
    await page.getByRole("link", { name: "Open Operate" }).click();
    await page.getByRole("group", { name: "Controls" }).getByRole("button", { name: "Connect", exact: true }).click();
    await expect(page.getByRole("slider", { name: "Shoulder pan" })).toBeVisible();
    const arm = () => page.screenshot({ clip: { x: 600, y: 80, width: 520, height: 400 } });
    const moves = async (ms: number) => { const before = await arm(); await page.waitForTimeout(ms); return !(await arm()).equals(before); };
    for (const other of ["Datasets", "Operate"]) {
      await page.getByRole("link", { name: other, exact: true }).click();
      await page.getByRole("link", { name: "Home", exact: true }).click();
      await expect(page.getByText("Simulated arm: Connected")).toBeVisible();
      await expect(page.getByText("Only the drawing moves.")).toBeVisible();
      expect(await moves(1500)).toBe(true);
    }
    await page.getByRole("button", { name: "Stand still" }).click();
    await page.waitForTimeout(200);
    expect(await moves(400)).toBe(false);
    await page.getByRole("button", { name: "Wave", exact: true }).click();
    expect(await moves(400)).toBe(true);
  });
});
