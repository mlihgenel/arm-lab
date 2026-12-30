import type { Page } from "@playwright/test";
import { expect, problemsOf, test, type Agent } from "./agent";

test.use({ assistant: true });

const ALL_PAGES = ["home", "operate", "record", "run", "datasets", "training", "scenes", "activity", "diagnostics", "settings"] as const;

async function open(page: Page, agent: Agent, place = "operate") {
  await page.goto(agent.link());
  await expect(page.getByText("You have control")).toBeVisible();
  await page.goto(`http://127.0.0.1:${agent.port}/#/${place}`);
}

async function nav(page: Page, place: string) {
  await page.evaluate((to) => { location.hash = `#/${to}`; }, place);
}

test("window and bubble never cover E-STOP, Stop, banners, or dialogs at 390, 900, 1000, 1366 and 1920 px", async ({ page, agent }) => {
  const problems = problemsOf(page);
  await open(page, agent, "operate");
  await page.getByRole("button", { name: "Connect", exact: true }).click();
  await page.getByRole("button", { name: "Start teleop" }).waitFor();

  // Pop out into floating window
  await page.getByRole("button", { name: "Open in a window" }).click();
  await expect(page.getByRole("region", { name: "Assistant window" })).toBeVisible();

  const sizes = [[390, 844], [900, 700], [1000, 700], [1366, 768], [1920, 1080]] as const;
  for (const [width, height] of sizes) {
    await page.setViewportSize({ width, height });
    const narrow = width < 900;

    // 1. With window / bottom sheet open:
    const region = page.getByRole("region", { name: narrow ? "Assistant" : "Assistant window" });
    await expect(region).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth), `window overflow at ${width}`).toBeLessThanOrEqual(width);

    // Click E-STOP (real click, not just trial) -> triggers E-STOP banner
    await page.getByRole("button", { name: "E-STOP" }).click();
    await expect(page.getByRole("button", { name: "Unlock" })).toBeVisible();
    // Click Unlock on the alert banner (real click)
    await page.getByRole("button", { name: "Unlock" }).click();
    await expect(page.getByRole("button", { name: "Unlock" })).toBeHidden();

    // Start teleop and click Stop in the dock (real click)
    await page.getByRole("button", { name: "Start teleop" }).click();
    const dockStop = page.getByRole("group", { name: "Controls" }).getByRole("button", { name: "Stop", exact: true });
    await expect(dockStop).toBeEnabled();
    await dockStop.click();
    await expect(page.getByRole("button", { name: "Start teleop" })).toBeEnabled();

    // Open Disconnect confirmation dialog and click Cancel inside it (real click)
    await page.getByRole("button", { name: "Disconnect" }).click();
    const dialog = page.getByRole("dialog");
    await expect(dialog).toBeVisible();
    await dialog.getByRole("button", { name: "Cancel" }).click();
    await expect(dialog).toBeHidden();

    // 2. Minimize to bubble and verify E-STOP, Unlock, Stop, Dialog again:
    await region.getByRole("button", { name: "Make it small" }).click();
    await expect(page.getByRole("button", { name: "Open the assistant" })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth), `bubble overflow at ${width}`).toBeLessThanOrEqual(width);

    await page.getByRole("button", { name: "E-STOP" }).click();
    await page.getByRole("button", { name: "Unlock" }).click();
    await expect(page.getByRole("button", { name: "Unlock" })).toBeHidden();

    await page.getByRole("button", { name: "Start teleop" }).click();
    await expect(dockStop).toBeEnabled();
    await dockStop.click();

    await page.getByRole("button", { name: "Disconnect" }).click();
    await expect(dialog).toBeVisible();
    await dialog.getByRole("button", { name: "Cancel" }).click();
    await expect(dialog).toBeHidden();

    // Reopen window/sheet for next size
    await page.getByRole("button", { name: "Open the assistant" }).click();
    await expect(region).toBeVisible();
  }
  expect(problems).toEqual([]);
});

test("conversation and draft survive all ten pages, transitions, and reload", async ({ page, agent }) => {
  const problems = problemsOf(page);
  await open(page, agent, "operate");

  // Send a message, then type an unsent draft
  const box = page.getByRole("textbox", { name: "Message" });
  await box.fill("LOOK");
  await page.keyboard.press("Enter");
  await expect(page.getByRole("log").getByText(/^Done/)).toBeVisible({ timeout: 20_000 });
  await box.fill("half typed message");

  // Open in floating window and drag it slightly
  await page.getByRole("button", { name: "Open in a window" }).click();
  const win = page.getByRole("region", { name: "Assistant window" });
  await expect(win).toBeVisible();
  const bar = win.locator("[data-drag-bar]");
  await win.evaluate((element) => Promise.all(element.getAnimations({ subtree: false }).map((one) => one.finished))); // it grows a little as it comes
  const beforeBox = (await win.boundingBox())!;
  await bar.focus();
  await page.keyboard.press("ArrowRight");
  await page.keyboard.press("ArrowRight");
  const movedBox = (await win.boundingBox())!;
  expect(movedBox.x).toBeGreaterThan(beforeBox.x);

  // Visit all ten pages: conversation, draft, and single Composer hold on every page
  for (const place of ALL_PAGES) {
    await nav(page, place);
    await expect(win, `window on ${place}`).toBeVisible();
    await expect(page.getByRole("textbox", { name: "Message" }), `one Composer on ${place}`).toHaveCount(1);
    await expect(page.getByRole("textbox", { name: "Message" }), `draft on ${place}`).toHaveValue("half typed message");
    await expect(page.getByRole("log").getByRole("button", { name: "Looked at the arm" }), `history on ${place}`).toBeVisible();
  }

  // Reload remembers floating window, moved position, and open conversation
  await page.reload();
  await expect(page.getByRole("region", { name: "Assistant window" })).toBeVisible();
  await expect.poll(async () => Math.abs((await win.boundingBox())!.x - movedBox.x)).toBeLessThanOrEqual(2);
  await expect(page.getByRole("log").getByRole("button", { name: "Looked at the arm" })).toBeVisible();

  // Dock back on Datasets -> TopBar A button appears and reopens window
  await nav(page, "datasets");
  await page.getByRole("button", { name: "Put it back in the panel" }).click();
  await expect(page.getByRole("region", { name: "Assistant window" })).toBeHidden();
  await page.getByRole("button", { name: "Open the assistant" }).click();
  await expect(page.getByRole("region", { name: "Assistant window" })).toBeVisible();

  // Dock back on Operate -> right panel opens on Assistant tab
  await nav(page, "operate");
  await page.getByRole("button", { name: "Put it back in the panel" }).click();
  await expect(page.getByRole("tab", { name: "Assistant" })).toHaveAttribute("aria-selected", "true");
  expect(problems).toEqual([]);
});

test("two tabs stay in sync and the view-only tab can stop from the bubble", async ({ context, agent }) => {
  const tab1 = await context.newPage();
  const tab2 = await context.newPage();
  const problems1 = problemsOf(tab1);
  const problems2 = problemsOf(tab2);

  await open(tab1, agent, "operate");
  await tab2.goto(agent.link());
  await expect(tab2.getByText("Another tab has control")).toBeVisible();
  await tab2.goto(`http://127.0.0.1:${agent.port}/#/datasets`);

  // Tab 2 opens window then shrinks to bubble on Datasets
  await tab2.getByRole("button", { name: "Open the assistant" }).click();
  await tab2.getByRole("button", { name: "Make it small" }).click();
  await expect(tab2.getByRole("button", { name: "Open the assistant" })).toBeVisible();

  // Tab 1 opens floating window and starts a LONG turn
  await tab1.getByRole("button", { name: "Open in a window" }).click();
  await tab1.getByRole("textbox", { name: "Message" }).fill("LONG");
  await tab1.keyboard.press("Enter");
  await expect(tab1.getByRole("log").getByText(/^word word/)).toBeVisible({ timeout: 20_000 });

  // Tab 2's bubble shows working state + Stop button, and Stop works even without control
  await expect(tab2.getByRole("button", { name: "Assistant is working. Open it" })).toBeVisible({ timeout: 10_000 });
  const bubbleStop = tab2.getByRole("button", { name: "Stop", exact: true });
  await expect(bubbleStop).toBeVisible();
  await bubbleStop.click();
  await expect(tab1.getByRole("log").getByText("You stopped it.")).toBeVisible({ timeout: 10_000 });

  // Opening bubble in Tab 2 shows the same conversation
  await tab2.getByRole("button", { name: /Open (the assistant|it)/ }).click();
  await expect(tab2.getByRole("log").getByText("You stopped it.")).toBeVisible();
  expect(problems1).toEqual([]);
  expect(problems2).toEqual([]);
});

test("the last button of a long page can be scrolled out from under the bubble", async ({ page, agent }) => {
  await open(page, agent, "settings/assistant");
  await page.setViewportSize({ width: 390, height: 700 });
  const bubble = page.locator("[data-narrow]").getByRole("button", { name: "Open the assistant" });
  await expect(bubble).toBeVisible();
  await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
  const last = await page.evaluate(() => Math.max(...[...document.querySelectorAll("main button, main a, main input")].map((one) => one.getBoundingClientRect().bottom)));
  expect(last).toBeLessThanOrEqual((await bubble.boundingBox())!.y);
});

async function beginRecord(page: Page, name: string, length: string, connect = true) {
  const dock = page.getByRole("group", { name: "Controls" });
  if (connect) await dock.getByRole("button", { name: "Connect" }).click();
  if (name) await page.getByLabel("Name").fill(name);
  await page.getByLabel("Task").fill("Put the cube in the tray");
  await page.getByLabel("Episodes").fill("1");
  await page.getByLabel("Length").fill(length);
  await page.getByLabel("Countdown", { exact: true }).fill("0");
  await dock.getByRole("button", { name: "Start recording" }).click();
  await expect(dock.getByRole("button", { name: "Start episode 1" })).toBeEnabled({ timeout: 20_000 });
  return dock;
}

test("About chip shows on Datasets, sends with the message, and X omits it for one message", async ({ page, agent }) => {
  const problems = problemsOf(page);
  await open(page, agent, "record");
  const dock = await beginRecord(page, "red-cube-tray", "1");
  await dock.getByRole("button", { name: "Start episode 1" }).click();
  await expect(dock.getByRole("button", { name: "Keep" })).toBeEnabled({ timeout: 15_000 });
  await dock.getByRole("button", { name: "Keep" }).click();
  await expect(page.getByRole("region", { name: "Recorded" })).toContainText("1 episode in this dataset", { timeout: 20_000 });

  await nav(page, "datasets");
  await page.getByRole("link", { name: "red-cube-tray" }).click();
  await expect(page).toHaveURL(/#\/datasets\/[^/]+$/);
  await page.getByRole("button", { name: "Open the assistant" }).click();
  const win = page.getByRole("region", { name: "Assistant window" });
  await expect(win.getByText("About: red-cube-tray")).toBeVisible();
  await expect(win.getByRole("button", { name: "Is this ready to train?" })).toBeVisible();

  const box = win.getByRole("textbox", { name: "Message" });
  await box.fill("First question");
  await page.keyboard.press("Enter");
  await expect(win.getByRole("log").getByText(/^Done:/)).toHaveCount(1, { timeout: 20_000 });
  await expect(win.getByRole("log").getByText("About: red-cube-tray")).toHaveCount(1);

  await win.getByRole("button", { name: "Do not send what is on the screen" }).click();
  await expect(win.getByRole("button", { name: "Do not send what is on the screen" })).toBeHidden();
  await box.fill("Second question");
  await expect(win.getByRole("button", { name: "Send" })).toBeEnabled(); // the first answer is over
  await page.keyboard.press("Enter");
  await expect(win.getByRole("log").getByText(/^Done:/)).toHaveCount(2, { timeout: 20_000 });
  await expect(win.getByRole("log").getByText("About: red-cube-tray")).toHaveCount(1);
  await expect(win.getByRole("button", { name: "Do not send what is on the screen" })).toBeVisible();
  expect(problems).toEqual([]);
});

test("panel_open opens Training only in the sending tab, and refuses while an unsaved draft is open", async ({ context, agent }) => {
  agent.trainings();
  const [tab1, tab2] = [await context.newPage(), await context.newPage()];
  const [problems1, problems2] = [problemsOf(tab1), problemsOf(tab2)];

  await open(tab1, agent, "operate");
  await tab2.goto(agent.link());
  await expect(tab2.getByText("Another tab has control")).toBeVisible();
  await tab2.goto(`http://127.0.0.1:${agent.port}/#/datasets`);

  await tab1.getByRole("button", { name: "Open in a window" }).click();
  const win1 = tab1.getByRole("region", { name: "Assistant window" });
  await win1.getByRole("textbox", { name: "Message" }).fill('TOOL panel_open {"page": "training", "id": "aaaaaaaaaaaa"}');
  await tab1.keyboard.press("Enter");

  await expect(tab1).toHaveURL(/#\/training\/run\/aaaaaaaaaaaa/, { timeout: 20_000 });
  await expect(win1.getByRole("log").getByText(/^Done:/)).toHaveCount(1, { timeout: 20_000 });
  await expect(tab2).toHaveURL(/#\/datasets$/);
  await expect(win1.getByText("About: pencil · 20,000 steps")).toBeVisible();

  await nav(tab1, "settings/training");
  const limitInput = tab1.locator("main input[type='text']");
  await expect(limitInput).toBeVisible({ timeout: 10_000 });
  await limitInput.fill("42");
  await expect(tab1.locator("main").getByText("not saved")).toBeVisible();

  await win1.getByRole("textbox", { name: "Message" }).fill('TOOL panel_open {"page": "training", "id": "bbbbbbbbbbbb"}');
  await expect(win1.getByRole("button", { name: "Send" })).toBeEnabled(); // the answer before is over
  await tab1.keyboard.press("Enter");
  await expect(win1.getByRole("log").getByText(/^Done:/)).toHaveCount(2, { timeout: 20_000 });
  await expect(tab1).toHaveURL(/#\/settings\/training$/);
  await expect(win1.getByRole("log").getByRole("link", { name: "Open it" }).last()).toHaveAttribute("href", "#/training/run/bbbbbbbbbbbb");

  await tab1.getByRole("button", { name: "Discard" }).click();
  await nav(tab1, "settings/assistant");
  await tab1.getByLabel("Key name").fill("unfinished app name");
  await win1.getByRole("textbox", { name: "Message" }).fill('TOOL panel_open {"page": "home"}');
  await expect(win1.getByRole("button", { name: "Send" })).toBeEnabled();
  await tab1.keyboard.press("Enter");
  await expect(win1.getByRole("log").getByText(/^Done:/)).toHaveCount(3, { timeout: 20_000 });
  await expect(tab1).toHaveURL(/#\/settings\/assistant$/);
  await expect(tab1.getByLabel("Key name")).toHaveValue("unfinished app name");
  expect(problems1).toEqual([]);
  expect(problems2).toEqual([]);
});

async function assertButtonUnobstructed(button: ReturnType<Page["getByRole"]>, label: string) {
  for (const block of ["end", "center"] as const) {
    await button.evaluate((el, b) => el.scrollIntoView({ block: b, inline: "nearest" }), block);
    const hits = await button.evaluate((el) => {
      const r = el.getBoundingClientRect();
      return [[r.left + r.width / 2, r.top + r.height / 2], [r.left + 3, r.top + 3], [r.right - 3, r.top + 3], [r.left + 3, r.bottom - 3], [r.right - 3, r.bottom - 3]].map(([x, y]) => {
        const hit = document.elementFromPoint(x!, y!);
        return { x: Math.round(x!), y: Math.round(y!), ok: Boolean(hit && (hit === el || el.contains(hit))), got: hit?.tagName ?? "null" };
      });
    });
    for (const h of hits) expect(h.ok, `${label} (block=${block}) hit at (${h.x},${h.y}) got ${h.got}`).toBe(true);
  }
}

test("narrow sheet and bubble never cover Stop or Stop and discard at 390x844, 390x450, 320x360", async ({ page, agent }) => {
  const problems = problemsOf(page);
  await open(page, agent, "operate");
  await page.getByRole("button", { name: "Connect", exact: true }).click();
  await page.getByRole("button", { name: "Start teleop" }).click();

  // Another system draws the same text a little wider: the bar on top must not grow by a line for that.
  await page.addStyleTag({ content: "* { letter-spacing: 0.25px; }" });
  const sizes = [[390, 844], [390, 450], [320, 360]] as const;
  const dockStop = page.getByRole("group", { name: "Controls" }).getByRole("button", { name: "Stop", exact: true });
  await expect(dockStop).toBeEnabled();
  for (const [width, height] of sizes) {
    await page.setViewportSize({ width, height });
    await expect(page.getByRole("button", { name: "Open the assistant" })).toBeVisible();
    await assertButtonUnobstructed(dockStop, `teleop Stop bubble ${width}x${height}`);
    await page.getByRole("button", { name: "Open the assistant" }).click();
    await expect(page.getByRole("region", { name: "Assistant" })).toBeVisible();
    await assertButtonUnobstructed(dockStop, `teleop Stop sheet ${width}x${height}`);
    await page.getByRole("button", { name: "Make it small" }).click();
  }

  await dockStop.click();
  await nav(page, "record");
  await page.setViewportSize({ width: 390, height: 844 });
  const recordDock = await beginRecord(page, "narrow-rec", "20", false);
  await recordDock.getByRole("button", { name: "Start episode 1" }).click();
  const stopDiscard = recordDock.getByRole("button", { name: "Stop and discard" });
  await expect(stopDiscard).toBeEnabled({ timeout: 15_000 });
  for (const [width, height] of sizes) {
    await page.setViewportSize({ width, height });
    await assertButtonUnobstructed(stopDiscard, `record Stop and discard bubble ${width}x${height}`);
    await page.getByRole("button", { name: "Open the assistant" }).click();
    await expect(page.getByRole("region", { name: "Assistant" })).toBeVisible();
    await assertButtonUnobstructed(stopDiscard, `record Stop and discard sheet ${width}x${height}`);
    await page.getByRole("button", { name: "Make it small" }).click();
  }
  expect(problems).toEqual([]);
});

test("long draft in short window and sheet keeps Send visible and leaves room for the chat log", async ({ page, agent }) => {
  const problems = problemsOf(page);
  await open(page, agent, "operate");
  await page.getByRole("button", { name: "Open in a window" }).click();
  const longDraft = "draft ".repeat(180);
  for (const [width, height, narrow] of [[390, 450, true], [320, 360, true], [900, 320, false]] as const) {
    await page.setViewportSize({ width, height });
    const region = page.getByRole("region", { name: narrow ? "Assistant" : "Assistant window" });
    await expect(region).toBeVisible();
    const box = region.getByRole("textbox", { name: "Message" });
    await box.fill(longDraft);
    const [rBox, tBox, sBox, lBox] = (await Promise.all([region.boundingBox(), box.boundingBox(), region.getByRole("button", { name: "Send" }).boundingBox(), region.getByRole("log").boundingBox()])) as [NonNullable<Awaited<ReturnType<typeof region.boundingBox>>>, NonNullable<Awaited<ReturnType<typeof box.boundingBox>>>, NonNullable<Awaited<ReturnType<typeof region.boundingBox>>>, NonNullable<Awaited<ReturnType<typeof region.boundingBox>>>];
    expect(tBox.y + tBox.height, `textarea inside region ${width}x${height}`).toBeLessThanOrEqual(rBox.y + rBox.height + 1);
    expect(sBox.y + sBox.height, `Send inside viewport ${width}x${height}`).toBeLessThanOrEqual(height);
    expect(sBox.y + sBox.height, `Send inside region ${width}x${height}`).toBeLessThanOrEqual(rBox.y + rBox.height + 1);
    expect(lBox.height, `log height ${width}x${height}`).toBeGreaterThanOrEqual(40);
  }
  expect(problems).toEqual([]);
});

test("tall Record dock clears floating window and bubble, live drag clamps on shrink, and stage bubble offers chat Stop", async ({ page, agent }) => {
  const problems = problemsOf(page);
  await open(page, agent, "operate");
  await page.getByRole("button", { name: "Open in a window" }).click();
  const win = page.getByRole("region", { name: "Assistant window" });
  await win.getByRole("textbox", { name: "Message" }).fill("LONG");
  await page.keyboard.press("Enter");
  await expect(win.getByRole("log").getByText(/^word word/)).toBeVisible({ timeout: 20_000 });
  await win.getByRole("button", { name: "Make it small" }).click();
  const bubbleStop = page.locator("[data-stage]").getByRole("button", { name: "Stop", exact: true });
  await expect(bubbleStop).toBeVisible();
  await bubbleStop.click();
  await page.getByRole("button", { name: /Open (the assistant|it)/ }).click();
  await expect(win.getByRole("log").getByText("You stopped it.")).toBeVisible({ timeout: 10_000 });

  await page.setViewportSize({ width: 1366, height: 768 });
  const bar = win.locator("[data-drag-bar]");
  const bBox = (await bar.boundingBox())!;
  await page.mouse.move(bBox.x + 20, bBox.y + 20);
  await page.mouse.down();
  await page.mouse.move(1100, bBox.y + 20, { steps: 5 });
  await page.setViewportSize({ width: 900, height: 700 });
  await expect.poll(async () => { const b = (await win.boundingBox())!; return b.x + b.width; }).toBeLessThanOrEqual(900);
  await page.mouse.up();

  await page.setViewportSize({ width: 1366, height: 768 });
  await nav(page, "record");
  const dock = await beginRecord(page, "", "20");
  for (const [width, height] of [[900, 700], [900, 400]] as const) {
    await page.setViewportSize({ width, height });
    await bar.focus();
    for (let i = 0; i < 12; i++) await page.keyboard.press("ArrowDown");
    await expect.poll(async () => {
      const [dockBox, winBox] = [(await dock.boundingBox())!, (await win.boundingBox())!];
      return winBox.y + winBox.height <= dockBox.y;
    }, { message: `window above tall dock at ${width}x${height}` }).toBe(true);
    await win.getByRole("button", { name: "Make it small" }).click();
    const dockBox = (await dock.boundingBox())!;
    const wrapBox = (await page.locator("[data-stage]").boundingBox())!;
    expect(wrapBox.y + wrapBox.height, `bubble above tall dock at ${width}x${height}`).toBeLessThanOrEqual(dockBox.y);
    expect(wrapBox.x, `bubble right of rail at ${width}x${height}`).toBeGreaterThanOrEqual(88);
    expect(wrapBox.x + wrapBox.width, `bubble inside viewport at ${width}x${height}`).toBeLessThanOrEqual(width);
    await page.getByRole("button", { name: /Open (the assistant|it)/ }).click();
    await expect(win).toBeVisible();
  }
  expect(problems).toEqual([]);
});
