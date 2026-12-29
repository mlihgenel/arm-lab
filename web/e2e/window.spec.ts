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
  const afterReload = (await page.getByRole("region", { name: "Assistant window" }).boundingBox())!;
  expect(Math.abs(afterReload.x - movedBox.x)).toBeLessThanOrEqual(2);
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
  const bubble = page.getByRole("button", { name: "Open the assistant" });
  await expect(bubble).toBeVisible();
  await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
  const last = await page.evaluate(() => Math.max(...[...document.querySelectorAll("main button, main a, main input")].map((one) => one.getBoundingClientRect().bottom)));
  expect(last).toBeLessThanOrEqual((await bubble.boundingBox())!.y);
});

test("About chip shows on Datasets, sends with the message, and X omits it for one message", async ({ page, agent }) => {
  const problems = problemsOf(page);
  await open(page, agent, "record");

  // Record a 1-episode mock dataset so Datasets has a real entry without extra packages
  const dock = page.getByRole("group", { name: "Controls" });
  await dock.getByRole("button", { name: "Connect" }).click();
  await page.getByLabel("Name").fill("red-cube-tray");
  await page.getByLabel("Task").fill("Put the cube in the tray");
  await page.getByLabel("Episodes").fill("1");
  await page.getByLabel("Length").fill("1");
  await page.getByLabel("Countdown", { exact: true }).fill("0");
  await dock.getByRole("button", { name: "Start recording" }).click();
  await expect(dock.getByRole("button", { name: "Start episode 1" })).toBeEnabled({ timeout: 20_000 });
  await dock.getByRole("button", { name: "Start episode 1" }).click();
  await expect(dock.getByRole("button", { name: "Keep" })).toBeEnabled({ timeout: 15_000 });
  await dock.getByRole("button", { name: "Keep" }).click();
  await expect(page.getByRole("region", { name: "Recorded" })).toContainText("1 episode in this dataset", { timeout: 20_000 });

  // Open Datasets and select the recorded dataset
  await nav(page, "datasets");
  await page.getByRole("link", { name: "red-cube-tray" }).click();
  await expect(page).toHaveURL(/#\/datasets\/[^/]+$/);

  // Open floating assistant window from TopBar
  await page.getByRole("button", { name: "Open the assistant" }).click();
  const win = page.getByRole("region", { name: "Assistant window" });
  await expect(win).toBeVisible();

  // About chip and page-aware suggestion appear for the open dataset
  await expect(win.getByText("About: red-cube-tray")).toBeVisible();
  await expect(win.getByRole("button", { name: "Is this ready to train?" })).toBeVisible();

  // Send first message -> turn carries the About badge
  const box = win.getByRole("textbox", { name: "Message" });
  await box.fill("First question");
  await page.keyboard.press("Enter");
  await expect(win.getByRole("log").getByText(/^Done:/)).toHaveCount(1, { timeout: 20_000 });
  await expect(win.getByRole("log").getByText("About: red-cube-tray")).toHaveCount(1);

  // Dismiss chip with X -> second message sends without About, then chip returns
  await win.getByRole("button", { name: "Do not send what is on the screen" }).click();
  await expect(win.getByRole("button", { name: "Do not send what is on the screen" })).toBeHidden();
  await box.fill("Second question");
  await page.keyboard.press("Enter");
  await expect(win.getByRole("log").getByText(/^Done:/)).toHaveCount(2, { timeout: 20_000 });
  await expect(win.getByRole("log").getByText("About: red-cube-tray")).toHaveCount(1);
  await expect(win.getByRole("button", { name: "Do not send what is on the screen" })).toBeVisible();

  expect(problems).toEqual([]);
});

test("panel_open opens Training only in the sending tab, and refuses while an unsaved draft is open", async ({ context, agent }) => {
  agent.trainings();
  const tab1 = await context.newPage();
  const tab2 = await context.newPage();
  const problems1 = problemsOf(tab1);
  const problems2 = problemsOf(tab2);

  await open(tab1, agent, "operate");
  await tab2.goto(agent.link());
  await expect(tab2.getByText("Another tab has control")).toBeVisible();
  await tab2.goto(`http://127.0.0.1:${agent.port}/#/datasets`);

  // Tab 1 opens assistant window and triggers panel_open for a seeded training
  await tab1.getByRole("button", { name: "Open in a window" }).click();
  const win1 = tab1.getByRole("region", { name: "Assistant window" });
  await expect(win1).toBeVisible();
  await win1.getByRole("textbox", { name: "Message" }).fill('TOOL panel_open {"page": "training", "id": "aaaaaaaaaaaa"}');
  await tab1.keyboard.press("Enter");

  // Tab 1 navigates to Training; Tab 2 stays on Datasets
  await expect(tab1).toHaveURL(/#\/training\/run\/aaaaaaaaaaaa/, { timeout: 20_000 });
  await expect(win1.getByRole("log").getByText(/^Done:/)).toHaveCount(1, { timeout: 20_000 });
  await expect(tab2).toHaveURL(/#\/datasets$/);
  await expect(win1.getByText("About: pencil · 20,000 steps")).toBeVisible();

  // Create an unsaved Settings draft in Tab 1 -> panel_open must NOT navigate away, leaving link visible
  await nav(tab1, "settings/training");
  const limitInput = tab1.locator("main input[type='text']");
  await expect(limitInput).toBeVisible({ timeout: 10_000 });
  await limitInput.fill("42");
  await expect(tab1.locator("main").getByText("not saved")).toBeVisible();

  await win1.getByRole("textbox", { name: "Message" }).fill('TOOL panel_open {"page": "training", "id": "bbbbbbbbbbbb"}');
  await tab1.keyboard.press("Enter");
  await expect(win1.getByRole("log").getByText(/^Done:/)).toHaveCount(2, { timeout: 20_000 });

  await expect(tab1).toHaveURL(/#\/settings\/training$/);
  await expect(win1.getByRole("log").getByRole("link", { name: "Open it" }).last()).toHaveAttribute("href", "#/training/run/bbbbbbbbbbbb");
  expect(problems1).toEqual([]);
  expect(problems2).toEqual([]);
});
