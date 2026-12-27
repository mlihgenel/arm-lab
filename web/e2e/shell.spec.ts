import type { Page } from "@playwright/test";
import { expect, problemsOf, test } from "./agent";

/** Commands that have no button in the new panel yet, sent as the page would. */
async function command(page: Page, type: string) {
  await page.evaluate(async (name) => {
    const proof = sessionStorage.getItem("armlab.browser-proof")!;
    const session = await fetch("/api/session", { method: "POST", headers: { "Content-Type": "application/json", "X-Armlab-Browser": proof }, body: '{"ticket":null}' });
    const { tab } = await session.json();
    const socket = new WebSocket(`ws://${location.host}/ws`, ["armlab.v1", tab]);
    await new Promise((resolve) => { socket.onmessage = resolve; });
    const headers = { "Content-Type": "application/json", "X-Armlab-Tab": tab };
    await fetch("/api/session/take", { method: "POST", headers });
    const answer = await fetch("/api/cmd", { method: "POST", headers, body: JSON.stringify({ type: name, args: {}, v: 1 }) });
    if ((await answer.json()).type !== "ack") throw new Error("not accepted");
    await fetch("/api/session/release", { method: "POST", headers });
    setTimeout(() => socket.close(), 0);
  }, type);
}

test("opens, connects and stops", async ({ page, agent }) => {
  const problems = problemsOf(page);
  await page.goto(agent.link());
  await expect(page).toHaveURL(/:\d+\/#\/home$/); // the ticket does not stay in the address
  await expect(page.getByText("You have control")).toBeVisible();
  await expect(page.getByText("Not connected", { exact: true })).toBeVisible();

  await page.getByRole("button", { name: "You have control" }).click();
  await page.getByRole("button", { name: "Release control" }).click();
  await command(page, "connect");
  await expect(page.getByText("Connected", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Take control" }).click();
  await expect(page.getByText("You have control")).toBeVisible();

  await page.keyboard.press("Space");
  await expect(page.getByText("Emergency stop is on.")).toBeVisible();
  await page.getByRole("button", { name: "Unlock" }).click();
  await expect(page.getByText("Emergency stop is on.")).toBeHidden();
  await page.reload();
  await expect(page.getByText("You have control")).toBeVisible();
  expect(problems).toEqual([]);
});

test("six tabs open, E-STOP is confirmed on the first try", async ({ context, agent }) => {
  const tabs: Page[] = [];
  for (let i = 0; i < 6; i++) {
    const page = await context.newPage();
    await page.goto(agent.link());
    await expect(page.getByRole("button", { name: "E-STOP" })).toBeVisible();
    tabs.push(page);
  }
  const last = tabs.at(-1)!;
  const answers: number[] = [];
  last.on("response", (response) => { if (response.url().endsWith("/api/estop")) answers.push(response.status()); });
  // "Stopped" is shown for four seconds. Six 3D views without a graphics card can keep the page from
  // answering for longer, so the page itself writes down what the button said.
  await last.evaluate(() => {
    const label = document.querySelector("button[data-state] [aria-live=assertive]")!, said: string[] = [];
    new MutationObserver(() => said.push(label.textContent!)).observe(label, { childList: true, characterData: true, subtree: true });
    Object.assign(window, { said });
  });
  await last.keyboard.press("Space");
  const said = () => last.evaluate(() => (window as unknown as { said: string[] }).said.slice(0, 2));
  await expect.poll(said, { timeout: test.info().timeout / 2 }).toEqual(["Sending…", "Stopped"]);
  expect(answers[0]).toBe(200);
  // The first request must not wait for a free connection, nor for the agent. How often it was sent says
  // nothing about that: a page that is busy drawing for three seconds reads the answer late and asks again.
  const first = await last.evaluate(() => {
    const sent = (performance.getEntriesByType("resource") as PerformanceResourceTiming[]).find((entry) => entry.name.endsWith("/api/estop"))!;
    return sent.responseEnd - sent.startTime;
  });
  expect(first).toBeLessThan(1000);
});

test("a stopped agent is reported and found again", async ({ page, agent }) => {
  test.skip(process.platform === "win32", "no SIGSTOP");
  await page.goto(agent.link());
  await expect(page.getByText("You have control")).toBeVisible();
  agent.signal("SIGSTOP");
  await expect(page.getByText("Connection lost, reconnecting.")).toBeVisible({ timeout: 10_000 });
  await expect(page.getByRole("button", { name: "E-STOP" })).toBeEnabled();
  agent.signal("SIGCONT");
  await expect(page.getByText("Connection lost, reconnecting.")).toBeHidden({ timeout: 15_000 });
});

test("after a restart of the agent the tab says how to open the panel again", async ({ page, agent }) => {
  await page.goto(agent.link());
  await expect(page.getByText("You have control")).toBeVisible();
  await agent.kill();
  await expect(page.getByText("Connection lost, reconnecting.")).toBeVisible();
  await agent.start();
  await expect(page.getByText("This tab is not paired with the agent")).toBeVisible({ timeout: 15_000 });
  await page.goto(agent.link());
  await expect(page.getByText("You have control")).toBeVisible();
});

test("nothing covers the emergency stop at any width", async ({ page, agent }) => {
  await page.goto(agent.link());
  await expect(page.getByText("You have control")).toBeVisible();
  for (const [width, height] of [[1366, 768], [900, 700], [683, 384], [500, 800], [360, 640]] as const) {
    await page.setViewportSize({ width, height });
    for (const route of ["home", "operate", "record", "settings"]) {
      await page.goto(`http://127.0.0.1:${agent.port}/#/${route}`);
      const button = page.getByRole("button", { name: "E-STOP" });
      const box = (await button.boundingBox())!;
      expect(box.x + box.width, `${route} at ${width}`).toBeLessThanOrEqual(width);
      expect(box.y + box.height, `${route} at ${width}`).toBeLessThanOrEqual(height);
      expect(width - box.x - box.width, `${route} at ${width}: in the corner`).toBeLessThanOrEqual(36);
      await button.click({ trial: true }); // fails when something is on top of it
      expect(await page.evaluate(() => document.documentElement.scrollWidth), `${route} at ${width}`).toBeLessThanOrEqual(width);
    }
  }
});
