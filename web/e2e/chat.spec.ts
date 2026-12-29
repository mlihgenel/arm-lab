import type { Page } from "@playwright/test";
import { expect, problemsOf, test, type Agent } from "./agent";

test.use({ assistant: true });
/** As soon as it can be sent: the answer before it is on the page a little earlier than it is over. */
const say = async (page: Page, text: string) => {
  await page.getByRole("textbox", { name: "Message" }).fill(text);
  await expect(page.getByRole("button", { name: "Send", exact: true })).toBeEnabled();
  await page.keyboard.press("Enter");
};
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
    if (width > 899) {
      await expect.poll(async () => (await over(page))[1], { message: `height at ${width}` }).toBeLessThanOrEqual(0);
      await expect(page.getByRole("textbox", { name: "Message" })).toBeVisible();
      await page.getByRole("tab", { name: "Controls" }).click({ trial: true }); // nothing lies over it
      await stop(page).click({ trial: true });
      const dock = await page.getByRole("group", { name: "Controls" }).boundingBox(), side = await page.getByRole("group", { name: "Details" }).boundingBox();
      const hint = await page.getByText(/^Drag to turn/).boundingBox();
      expect(hint!.x + hint!.width, `hint at ${width}`).toBeLessThanOrEqual(side!.x);
      expect(dock!.x + dock!.width <= side!.x || dock!.y >= side!.y + side!.height || side!.y >= dock!.y + dock!.height, `dock and panel at ${width}`).toBe(true);
    } else {
      // Below 900 px the chat lives in the bubble and opens from the bottom as a sheet.
      await page.getByRole("button", { name: /Assistant is working\. Open it|Open the assistant/ }).click();
      const sheet = page.getByRole("region", { name: "Assistant" });
      await expect(sheet.getByRole("textbox", { name: "Message" })).toBeVisible();
      await sheet.getByRole("button", { name: "Stop", exact: true }).click({ trial: true });
      const dock = await page.getByRole("group", { name: "Controls" }).boundingBox(), side = await page.getByRole("group", { name: "Details" }).boundingBox();
      expect(dock!.x + dock!.width <= side!.x || dock!.y >= side!.y + side!.height || side!.y >= dock!.y + dock!.height, `dock and panel at ${width}`).toBe(true);
      await sheet.getByRole("button", { name: "Make it small" }).click();
      // Restore docked mode before returning to desktop width
      await page.setViewportSize({ width: 1366, height: 768 });
      await page.getByRole("button", { name: /Open (the assistant|it)/ }).click();
      await page.getByRole("button", { name: "Put it back in the panel" }).click();
    }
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

test("the dock covers neither the chat nor its closed line, however tall it gets", async ({ page, agent }) => {
  await open(page, agent);
  await page.getByRole("button", { name: "Connect", exact: true }).click();
  await page.getByRole("button", { name: "Start teleop" }).waitFor();
  const dock = page.getByRole("group", { name: "Controls" }), hide = page.getByRole("button", { name: "Hide panel" });
  await hide.click(); // chosen by hand: it does not close or open with the width any more
  for (const stopped of [false, true]) {
    if (stopped) { await page.getByRole("img", { name: /3D view/ }).focus(); await page.keyboard.press("Space"); await page.getByRole("button", { name: "Unlock" }).waitFor(); }
    for (const width of [920, 1100, 1250, 1420]) {
      await page.setViewportSize({ width, height: 700 });
      const line = page.getByRole("button", { name: "Tell the arm what to do" });
      const apart = async (box: { x: number; y: number; width: number; height: number }, what: string) => {
        const d = (await dock.boundingBox())!;
        expect(d.x + d.width <= box.x || box.y + box.height <= d.y, `${what} at ${width}, stopped ${stopped}`).toBe(true);
      };
      await expect(async () => apart((await line.boundingBox())!, "line")).toPass({ timeout: 3000 });
      await page.getByRole("button", { name: "Show panel" }).click();
      await expect(async () => apart((await page.getByRole("group", { name: "Details" }).boundingBox())!, "panel")).toPass({ timeout: 3000 });
      await hide.click();
    }
  }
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

test.describe("the simulated environment", () => {
  test.use({ fresh: true });
  test("the assistant connects and changes the scene with one permission", async ({ page, agent }) => {
    test.skip(!agent.simulates(), "needs MuJoCo");
    const problems = problemsOf(page);
    await open(page, agent);
    const dock = page.getByRole("group", { name: "Controls" });
    await expect(dock.getByRole("button", { name: "Connect", exact: true })).toBeEnabled();
    await say(page, "TOOL sim_connect {}");
    const permission = log(page).getByRole("group", { name: "Let it move the simulated arm?" });
    await permission.getByRole("button", { name: "Allow" }).click({ timeout: 20_000 });
    await expect(log(page).getByRole("button", { name: /Connected the simulated arm/ })).toBeVisible({ timeout: 30_000 });
    await expect(dock.getByRole("button", { name: "Start teleop" })).toBeEnabled();
    await expect(log(page).getByText(/^Done/)).toBeVisible();
    await say(page, 'TOOL sim_use_scene {"scene":"pencil"}');
    await expect(log(page).getByRole("button", { name: /Changed the scene/ })).toBeVisible({ timeout: 30_000 });
    await expect(permission).toHaveCount(0);
    await expect(dock.getByRole("button", { name: "Start teleop" })).toBeEnabled();
    await page.getByRole("tab", { name: "Controls" }).click();
    await expect(page.getByRole("radiogroup", { name: "Scene" }).getByRole("radio", { name: "Pencil" })).toBeChecked();
    expect(problems).toEqual([]);
  });
});

test.describe("temporary simulated table", () => {
  test.use({ fresh: true });
  test("the assistant tries a checked scene and puts it back", async ({ page, agent }) => {
    test.skip(!agent.simulates(), "needs MuJoCo");
    test.setTimeout(180_000);
    const problems = problemsOf(page);
    await open(page, agent);
    const dock = page.getByRole("group", { name: "Controls" });
    await dock.getByRole("button", { name: "Connect", exact: true }).click();
    await expect(dock.getByRole("button", { name: "Start teleop" })).toBeEnabled({ timeout: 30_000 });
    await page.getByRole("button", { name: "Open in a window" }).click();
    await page.goto(`http://127.0.0.1:${agent.port}/#/datasets`);
    const draft = {
      version: 1,
      title: "Tidy desk",
      look: "studio",
      table: { size: [0.9, 0.9], material: "oak" },
      objects: [{ id: "block", shape: "box", size: [0.03, 0.03, 0.03], mass: 0.02, color: "#ff5f12", start: { x: [0.13, 0.26], y: [-0.13, 0.06], turn: [-180.0, 180.0] } }, { id: "mug", shape: "cylinder", size: [0.07, 0.07, 0.09], mass: 0.2, color: "#3f9f8c", start: { x: 0.3, y: -0.12, turn: 0.0 } }],
      containers: [{ id: "tray", shape: "bin", inner: [0.1, 0.1], height: 0.045, at: [0.18, 0.17], turn: 0.0, color: "#7889a3" }],
      task: { put: "block", in: "tray", text: "Put the block in the tray" },
      cameras: { scene: { from: "behind" } },
    };
    await say(page, `TOOL sim_try_scene ${JSON.stringify({ scene: draft })}`);
    await log(page).getByRole("group", { name: "Let it move the simulated arm?" }).getByRole("button", { name: "Allow" }).click({ timeout: 20_000 });
    await expect(log(page).getByRole("button", { name: "Put it back" })).toBeVisible({ timeout: 150_000 });
    await expect(page).toHaveURL(/#\/datasets$/);
    await expect(page.getByRole("link", { name: "Watch on Operate" })).toBeVisible();
    await expect(page.getByRole("img", { name: /Live picture of/ })).toBeVisible({ timeout: 15_000 });
    await page.getByRole("button", { name: /^(Dark|Light) theme$/ }).click();
    await expect(page.getByRole("link", { name: "Watch on Operate" })).toBeVisible();
    await page.setViewportSize({ width: 390, height: 800 });
    await expect(page.getByRole("link", { name: "Watch on Operate" })).toBeVisible();
    await page.setViewportSize({ width: 1366, height: 768 });
    await page.getByRole("button", { name: /^(Dark|Light) theme$/ }).click();
    await page.getByRole("link", { name: "Watch on Operate" }).click();
    await expect(page).toHaveURL(/#\/operate$/);
    await expect(dock.getByRole("button", { name: "Start teleop" })).toBeEnabled();
    await log(page).getByRole("button", { name: "Put it back" }).click();
    await expect(log(page).getByRole("button", { name: "Put it back" })).toHaveCount(0, { timeout: 30_000 });
    await expect(dock.getByRole("button", { name: "Start teleop" })).toBeEnabled({ timeout: 30_000 });
    const controls = page.getByRole("tab", { name: "Controls" });
    if (await controls.isVisible()) await controls.click();
    await expect(page.getByRole("radiogroup", { name: "Scene" }).getByRole("radio", { name: "Cube" })).toBeChecked();
    expect(problems).toEqual([]);
  });

  test("short sheets at 390x450 and 320x360 collapse live preview and keep Send, Stop, log, arm Stop, and E-STOP usable", async ({ page, agent }) => {
    test.skip(!agent.simulates(), "needs MuJoCo");
    test.setTimeout(180_000);
    const problems = problemsOf(page);
    await open(page, agent);
    const dock = page.getByRole("group", { name: "Controls" });
    await dock.getByRole("button", { name: "Connect", exact: true }).click();
    await expect(dock.getByRole("button", { name: "Start teleop" })).toBeEnabled({ timeout: 30_000 });
    await page.getByRole("button", { name: "Open in a window" }).click();
    await page.goto(`http://127.0.0.1:${agent.port}/#/datasets`);
    const draft = {
      version: 1, title: "Tidy desk", look: "studio", table: { size: [0.9, 0.9], material: "oak" },
      objects: [{ id: "block", shape: "box", size: [0.03, 0.03, 0.03], mass: 0.02, color: "#ff5f12", start: { x: [0.13, 0.26], y: [-0.13, 0.06], turn: [-180.0, 180.0] } }],
      containers: [{ id: "tray", shape: "bin", inner: [0.1, 0.1], height: 0.045, at: [0.18, 0.17], turn: 0.0, color: "#7889a3" }],
      task: { put: "block", in: "tray", text: "Put the block in the tray" },
      cameras: { scene: { from: "behind" } },
    };
    await say(page, `TOOL sim_try_scene ${JSON.stringify({ scene: draft })}`);
    await log(page).getByRole("group", { name: "Let it move the simulated arm?" }).getByRole("button", { name: "Allow" }).click({ timeout: 20_000 });
    await expect(log(page).getByRole("button", { name: "Put it back" })).toBeVisible({ timeout: 150_000 });

    const hitOk = async (loc: ReturnType<Page["getByRole"]>, label: string) => {
      await loc.evaluate((el) => el.scrollIntoView({ block: "center", inline: "nearest" }));
      const ok = await loc.evaluate((el) => {
        const r = el.getBoundingClientRect();
        const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
        return Boolean(hit && (hit === el || el.contains(hit)));
      });
      expect(ok, label).toBe(true);
    };

    const longDraft = "draft ".repeat(120);
    for (const [width, height] of [[390, 450], [320, 360]] as const) {
      await page.setViewportSize({ width, height });
      const sheet = page.getByRole("region", { name: "Assistant" });
      await expect(sheet).toBeVisible();
      // Live preview collapses to the single Watch on Operate link (no live picture box)
      await expect(sheet.getByRole("link", { name: "Watch on Operate" })).toBeVisible();
      await expect(sheet.getByRole("img", { name: /Live picture of/ })).toHaveCount(0);

      // Long draft: Send, textarea, and chat log stay completely inside the sheet & viewport
      const box = sheet.getByRole("textbox", { name: "Message" });
      await box.fill(longDraft);
      const sendBtn = sheet.getByRole("button", { name: "Send" });
      const sRect = (await sheet.boundingBox())!;
      const tRect = (await box.boundingBox())!;
      const bRect = (await sendBtn.boundingBox())!;
      const lRect = (await sheet.getByRole("log").boundingBox())!;
      expect(lRect.y, `log top inside sheet ${width}x${height}`).toBeGreaterThanOrEqual(sRect.y - 1);
      expect(lRect.height, `log height ${width}x${height}`).toBeGreaterThanOrEqual(40);
      expect(tRect.y + tRect.height, `textarea inside sheet ${width}x${height}`).toBeLessThanOrEqual(sRect.y + sRect.height + 1);
      expect(bRect.y, `Send top inside sheet ${width}x${height}`).toBeGreaterThanOrEqual(sRect.y);
      expect(bRect.y + bRect.height, `Send inside sheet ${width}x${height}`).toBeLessThanOrEqual(sRect.y + sRect.height + 1);
      expect(bRect.y + bRect.height, `Send inside viewport ${width}x${height}`).toBeLessThanOrEqual(height + 1);
      await hitOk(sendBtn, `Send clickable ${width}x${height}`);
      await hitOk(page.getByRole("button", { name: "E-STOP" }), `E-STOP clickable ${width}x${height}`);

      // During a live turn, Stop replaces Send and stays completely inside sheet & clickable
      await box.fill("LONG");
      await page.keyboard.press("Enter");
      await expect(sheet.getByRole("log").getByText(/^word word/).last()).toBeVisible({ timeout: 20_000 });
      await box.fill(longDraft);
      const chatStop = sheet.getByRole("button", { name: "Stop", exact: true });
      await expect(chatStop).toBeVisible();
      const sRect2 = (await sheet.boundingBox())!;
      const stopRect = (await chatStop.boundingBox())!;
      const lRect2 = (await sheet.getByRole("log").boundingBox())!;
      expect(lRect2.y, `log top during turn ${width}x${height}`).toBeGreaterThanOrEqual(sRect2.y - 1);
      expect(lRect2.height, `log height during turn ${width}x${height}`).toBeGreaterThanOrEqual(40);
      expect(stopRect.y + stopRect.height, `Stop inside sheet ${width}x${height}`).toBeLessThanOrEqual(sRect2.y + sRect2.height + 1);
      expect(stopRect.y + stopRect.height, `Stop inside viewport ${width}x${height}`).toBeLessThanOrEqual(height + 1);
      await chatStop.click();
      await expect(sheet.getByRole("log").getByText("You stopped it.").last()).toBeVisible({ timeout: 10_000 });
    }

    // On Operate with temporary table + active teleop, arm Stop and E-STOP remain clickable at 390x450 & 320x360
    await page.getByRole("region", { name: "Assistant" }).getByRole("link", { name: "Watch on Operate" }).click();
    await expect(page).toHaveURL(/#\/operate$/);
    await page.setViewportSize({ width: 1366, height: 768 });
    await dock.getByRole("button", { name: "Start teleop" }).click();
    const armStop = dock.getByRole("button", { name: "Stop", exact: true });
    await expect(armStop).toBeEnabled();
    for (const [width, height] of [[390, 450], [320, 360]] as const) {
      await page.setViewportSize({ width, height });
      const sheet = page.getByRole("region", { name: "Assistant" });
      await expect(sheet).toBeVisible();
      await sheet.getByRole("textbox", { name: "Message" }).fill(longDraft);
      await hitOk(armStop, `arm Stop clickable ${width}x${height}`);
      await hitOk(page.getByRole("button", { name: "E-STOP" }), `Operate E-STOP clickable ${width}x${height}`);
    }
    await armStop.click();
    expect(problems).toEqual([]);
  });
});
