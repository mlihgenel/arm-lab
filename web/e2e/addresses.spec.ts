import type { Page } from "@playwright/test";
import { expect, test } from "./agent";

const control = (page: Page) => expect(page.getByText("You have control")).toBeVisible();
/** Another address: only a new page load asks the agent (a new fragment alone does not). */
async function load(page: Page, url: string) {
  await page.goto("about:blank");
  await page.goto(url);
}

for (const former of ["/next", "/old"] as const) test(`${former} still pairs, and keeps the device list and the page`, async ({ page, agent }) => {
  const at = `http://127.0.0.1:${agent.port}`;
  await page.goto(`${agent.link(former)}&launcher=8790`);
  await control(page);
  await expect(page).toHaveURL(`${at}/#/home`); // paired, and the ticket is gone from the address
  expect(await page.evaluate(() => sessionStorage.getItem("armlab.launcher-port"))).toBe("8790");
  await load(page, `${at}${former}#/record`);
  await control(page);
  await expect(page).toHaveURL(`${at}/#/record`);
  await expect(page.getByRole("heading", { level: 1, name: "Record" })).toBeVisible();
});

test("bookmarks of the old panel open the page that took over", async ({ page, agent }) => {
  await page.goto(agent.link());
  await control(page);
  for (const [old, now, name] of [
    ["control", "operate", "Operate"], ["simulation", "operate", "Operate"], ["jobs", "activity", "Activity"], ["health", "diagnostics", "Diagnostics"],
    ["models", "training/models", "Training"], ["settings/hub", "settings/hub", "Settings"], ["datasets/add", "datasets/add", "Datasets"],
  ] as const) {
    await load(page, `http://127.0.0.1:${agent.port}/#/${old}`);
    await expect(page.getByRole("heading", { level: 1, name }), old).toBeAttached();
    await expect(page, old).toHaveURL(`http://127.0.0.1:${agent.port}/#/${now}`);
  }
});
