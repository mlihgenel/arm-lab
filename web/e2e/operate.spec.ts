import type { Page } from "@playwright/test";
import { expect, test } from "./agent";

/** Counts WebGL contexts and pictures, from before the page starts. */
async function count(page: Page) {
  await page.addInitScript(() => {
    const seen = { contexts: 0, draws: 0 };
    (window as unknown as { seen: typeof seen }).seen = seen;
    const known = new WeakSet<HTMLCanvasElement>();
    const real = HTMLCanvasElement.prototype.getContext;
    HTMLCanvasElement.prototype.getContext = function (this: HTMLCanvasElement, kind: string, ...rest: unknown[]) {
      const context = (real as (...all: unknown[]) => unknown).call(this, kind, ...rest);
      if (kind === "webgl2" && context && !known.has(this)) {
        known.add(this);
        seen.contexts++;
        const gl = context as WebGL2RenderingContext;
        const draw = gl.drawElements.bind(gl);
        gl.drawElements = (...all) => { seen.draws++; draw(...all); };
        const arrays = gl.drawArrays.bind(gl);
        gl.drawArrays = (...all) => { seen.draws++; arrays(...all); };
      }
      return context;
    } as typeof real;
  });
}
const seen = (page: Page) => page.evaluate(() => ({ ...(window as unknown as { seen: { contexts: number; draws: number } }).seen }));
const at = (page: Page, port: number, route: string) => page.goto(`http://127.0.0.1:${port}/#/${route}`);

test("connect, teleop, stop, rest pose, disconnect", async ({ page, agent }) => {
  const problems: string[] = [];
  page.on("console", (message) => { if (["error", "warning"].includes(message.type())) problems.push(message.text()); });
  page.on("pageerror", (error) => problems.push(error.message));
  await page.goto(agent.link());
  await expect(page.getByText("You have control")).toBeVisible();
  await at(page, agent.port, "operate");
  const dock = page.getByRole("group", { name: "Controls" });
  await dock.getByRole("button", { name: "Connect", exact: true }).click();
  await expect(dock.getByText("Holding its position")).toBeVisible();
  await expect(page.getByRole("img", { name: "Live picture of front" })).toBeVisible();
  await dock.getByRole("button", { name: "Save rest pose" }).click();
  await page.getByRole("button", { name: "Save this pose" }).click();
  await expect(dock.getByRole("button", { name: "Go to rest" })).toBeVisible();

  await dock.getByRole("button", { name: "Start teleop" }).click();
  await expect(dock.getByText("Following the leader")).toBeVisible({ timeout: 15_000 });
  const pan = page.getByRole("row", { name: /Shoulder pan/ });
  const before = await pan.textContent();
  await expect.poll(() => pan.textContent()).not.toBe(before);
  await dock.getByRole("button", { name: "Stop" }).click();
  await expect(dock.getByText("Holding its position")).toBeVisible();

  await page.getByRole("button", { name: "Disconnect" }).click();
  await page.getByRole("button", { name: "Move to rest, then disconnect" }).click();
  await expect(dock.getByRole("button", { name: "Connect", exact: true })).toBeVisible({ timeout: 20_000 });
  expect(problems).toEqual([]);
});

test("one 3D view for all pages, drawn only when something changes", async ({ page, agent }) => {
  await count(page);
  await page.goto(agent.link());
  await expect(page.getByText("You have control")).toBeVisible();
  await at(page, agent.port, "operate");
  await expect(page.getByRole("button", { name: "Front", exact: true })).toBeVisible();
  for (const route of ["record", "run", "home", "operate"]) {
    await at(page, agent.port, route);
    await page.waitForTimeout(150);
  }
  await page.waitForTimeout(500);
  const quiet = await seen(page);
  expect(quiet.contexts).toBe(1);
  expect(quiet.draws).toBeGreaterThan(0);
  await page.waitForTimeout(1000);
  expect((await seen(page)).draws).toBe(quiet.draws);
  await page.getByRole("button", { name: "Front", exact: true }).click();
  await expect.poll(async () => (await seen(page)).draws).toBeGreaterThan(quiet.draws);
});

test("the main button, Stop, E-STOP and the cameras fit without scrolling", async ({ page, agent }) => {
  await page.goto(agent.link());
  await expect(page.getByText("You have control")).toBeVisible();
  await at(page, agent.port, "operate");
  await page.getByRole("button", { name: "Connect", exact: true }).click();
  for (const [width, height] of [[1366, 768], [1024, 700], [900, 700]] as const) {
    await page.setViewportSize({ width, height });
    for (const target of [page.getByRole("button", { name: "Start teleop" }), page.getByRole("button", { name: "Stop", exact: true }),
      page.getByRole("button", { name: "E-STOP" }), page.getByRole("button", { name: "Show front large" })]) {
      await expect(target).toBeVisible();
      const box = (await target.boundingBox())!;
      expect(box.x + box.width, `${width}`).toBeLessThanOrEqual(width);
      expect(box.y + box.height, `${width}`).toBeLessThanOrEqual(height);
    }
    await page.getByRole("button", { name: "Start teleop" }).click({ trial: true });
    await page.getByRole("button", { name: "Show front large" }).click({ trial: true });
  }
});

test("a message covers neither the view buttons nor the panel, and the picture ends at the panel", async ({ page, agent }) => {
  await page.goto(agent.link());
  await expect(page.getByText("You have control")).toBeVisible();
  await at(page, agent.port, "operate");
  await page.getByRole("button", { name: "Connect", exact: true }).click();
  const picture = page.getByRole("img", { name: "Live picture of front" });
  await expect(picture).toBeVisible();
  await page.getByRole("button", { name: "Top", exact: true }).waitFor();
  await page.keyboard.press("Space");
  await expect(page.getByRole("button", { name: "Unlock" })).toBeVisible();
  for (const [width, height] of [[1366, 768], [1200, 700], [900, 700]] as const) {
    await page.setViewportSize({ width, height });
    for (const name of ["Grid", "Top", /^(Hide|Show) panel$/, "Unlock", "E-STOP"]) {
      await page.getByRole("button", { name, exact: true }).click({ trial: true });
    }
    const message = (await page.getByRole("alert").boundingBox())!;
    const details = page.getByRole("group", { name: "Details" });
    const panel = (await details.count()) ? await details.boundingBox() : null; // closed on narrow windows
    if (panel) expect(message.x + message.width, `${width}`).toBeLessThanOrEqual(panel.x);
  }
  await page.setViewportSize({ width: 1366, height: 768 });
  await page.getByRole("button", { name: "Show front large" }).click();
  const [box, panel] = [(await picture.boundingBox())!, (await page.getByRole("group", { name: "Details" }).boundingBox())!];
  expect(box.x + box.width).toBeLessThanOrEqual(panel.x + 1);
});

test("without a leader the simulated arm is moved with the sliders, and Stop holds it", async ({ page, agent }) => {
  await page.goto(agent.link());
  await expect(page.getByText("You have control")).toBeVisible();
  await at(page, agent.port, "operate");
  const dock = page.getByRole("group", { name: "Controls" });
  const pan = page.getByRole("slider", { name: "Shoulder pan" });
  const arm = async () => Number(await page.getByRole("row", { name: /Shoulder pan/ }).getByRole("cell").first().textContent());
  await expect(pan).toHaveCount(0); // not connected
  await dock.getByRole("button", { name: "Connect", exact: true }).click();
  await expect(dock.getByText("Move the joints with the sliders under Joints.")).toBeVisible();
  const box = (await pan.boundingBox())!, middle = box.y + box.height / 2;
  // To the right quarter with the pointer, in small steps as a hand does.
  await page.mouse.move(box.x + box.width / 2, middle);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width * 0.75, middle, { steps: 12 });
  await expect(dock.getByText("Moving where you put it…")).toBeVisible();
  await expect(page.getByText("Moving", { exact: true })).toBeVisible(); // in the top bar: it is not parking
  const asked = Number(await pan.inputValue());
  expect(asked).toBeGreaterThan(20);
  await page.mouse.up();
  await expect.poll(arm).toBeCloseTo(asked, 0);
  await expect(dock.getByText("Holding its position")).toBeVisible();
  // Far away, and stopped on the way: it stays where it is, also while the pointer still drags.
  await page.mouse.move(box.x + box.width * 0.75, middle);
  await page.mouse.down();
  await page.mouse.move(box.x + 2, middle, { steps: 3 });
  await expect.poll(arm).toBeLessThan(asked - 5);
  await page.evaluate(() => (document.querySelector("[aria-label=Controls]") ?? document).querySelectorAll("button").forEach((button) => { if (button.textContent === "Stop") button.click(); }));
  await expect(dock.getByText("Holding its position")).toBeVisible();
  await page.waitForTimeout(300); // the number on the page is a moment behind the arm
  const stopped = await arm();
  await page.mouse.move(box.x + box.width * 0.9, middle, { steps: 5 });
  await page.waitForTimeout(400);
  expect(await arm()).toBe(stopped);
  await page.mouse.up();
  await expect.poll(async () => Math.abs(Number(await pan.inputValue()) - (await arm()))).toBeLessThan(2);
  // The keyboard moves it as well, and Space on a slider is the emergency stop.
  await pan.focus();
  await page.keyboard.press("End");
  await expect(dock.getByText("Moving where you put it…")).toBeVisible();
  await page.keyboard.press("Space");
  await expect(dock.getByText("Emergency stop")).toBeVisible();
  await expect(pan).toHaveCount(0);
});
