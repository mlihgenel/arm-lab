import type { Page } from "@playwright/test";
import { expect, test } from "./agent";

const control = (page: Page) => expect(page.getByText("You have control")).toBeVisible();
/** Another address: only a new page load asks the agent (a new fragment alone does not). */
async function load(page: Page, url: string) {
  await page.goto("about:blank");
  await page.goto(url);
}

test("the former address still pairs, and keeps the device list and the page", async ({ page, agent }) => {
  const at = `http://127.0.0.1:${agent.port}`;
  await page.goto(`${agent.link("/next")}&launcher=8790`);
  await control(page);
  await expect(page).toHaveURL(`${at}/#/home`); // paired, and the ticket is gone from the address
  expect(await page.evaluate(() => sessionStorage.getItem("armlab.launcher-port"))).toBe("8790");
  await load(page, `${at}/next#/record`);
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

test("the old panel pairs, works and stays at its address, and links to the new one", async ({ page, agent }) => {
  const at = `http://127.0.0.1:${agent.port}`;
  const problems: string[] = [];
  page.on("console", (message) => { if (["error", "warning"].includes(message.type())) problems.push(message.text()); });
  page.on("pageerror", (error) => problems.push(error.message));
  await page.goto(agent.link("/old"));
  await page.getByRole("button", { name: "Connect", exact: true }).click();
  for (const name of ["Record", "Datasets", "Settings", "Control"]) {
    await page.getByRole("navigation").getByRole("link", { name, exact: true }).click();
    await expect(page).toHaveURL(new RegExp(`^${at}/old#/${name.toLowerCase()}`));
  }
  await page.keyboard.press("Space");
  await expect(page.getByRole("button", { name: "Unlock" })).toBeVisible();
  await page.reload();
  await page.getByRole("button", { name: "Unlock" }).click();
  await page.getByRole("link", { name: "New panel" }).click();
  await control(page); // the same browser: no new link is needed
  await expect(page).toHaveURL(new RegExp(`^${at}/(#/|$)`));
  expect(problems).toEqual([]);
});
