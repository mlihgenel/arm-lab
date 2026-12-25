import type { Page } from "@playwright/test";
import { expect, test } from "./agent";

test.use({ fresh: true });
function watch(page: Page) {
  const problems: string[] = [];
  page.on("console", (message) => { if (["error", "warning"].includes(message.type())) problems.push(message.text()); });
  page.on("pageerror", (error) => problems.push(error.message));
  return problems;
}
const arm = (page: Page, name: string) => page.locator("section").filter({ has: page.getByRole("heading", { name, exact: true }) });
async function fits(page: Page, where: string) {
  for (const width of [390, 1366]) {
    await page.setViewportSize({ width, height: 768 });
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth - innerWidth), { message: `${where} at ${width}` }).toBeLessThanOrEqual(0);
  }
}
async function begin(page: Page) {
  await page.getByRole("region", { name: "Next step" }).getByRole("link", { name: "Set up your arms" }).click();
  await expect(page.getByText("Both arms on USB")).toBeVisible();
  await page.getByRole("button", { name: "Start setup" }).click();
  await expect(page.getByRole("heading", { name: "Which USB port is each arm on?" })).toBeVisible({ timeout: 20_000 });
}
async function findPorts(page: Page) {
  for (const name of ["Follower", "Leader"]) {
    await arm(page, name).getByRole("button", { name: "Find this arm" }).click();
    await page.getByRole("button", { name: "Cable is out" }).click();
    await page.getByRole("button", { name: "Cable is back" }).click();
    await expect(arm(page, name).getByText("Found", { exact: true })).toBeVisible();
  }
}
async function toRange(page: Page, role: string) {
  await arm(page, role[0]!.toUpperCase() + role.slice(1)).getByRole("button", { name: `Calibrate the ${role}` }).click();
  await page.getByRole("checkbox").check();
  await page.getByRole("button", { name: "Start", exact: true }).click();
  await page.getByRole("button", { name: "The arm is in this pose" }).click();
  await expect(page.getByText("Step 3 of 4 · Range of motion")).toBeVisible();
}

test("a new computer: ports, cameras, calibration and the first connection", async ({ page, agent }) => {
  test.setTimeout(120_000);
  const problems = watch(page);
  await page.goto(agent.link());
  await expect(page).toHaveURL(/#\/home$/); // the setup is a choice
  await expect(page.getByText(/Your arms are not set up/)).toBeVisible();
  await fits(page, "home");
  await begin(page);
  await fits(page, "ports");
  await findPorts(page);
  await page.getByRole("button", { name: "Next" }).click();
  await page.getByRole("button", { name: "Find cameras" }).click();
  await expect(page.getByText("Works", { exact: true }).first()).toBeVisible();
  await fits(page, "cameras");
  await page.reload(); // comes back to the same step, with what was found
  await expect(page.getByRole("heading", { name: "Cameras" })).toBeVisible();
  await expect(page.getByText("Works", { exact: true }).first()).toBeVisible();
  await page.getByRole("button", { name: "Next" }).click();
  await fits(page, "calibration");
  for (const role of ["follower", "leader"]) {
    await toRange(page, role);
    await fits(page, `range of the ${role}`);
    await page.getByRole("button", { name: "Done" }).click({ timeout: 30_000 }); // the made-up arm moves by itself
    await page.getByLabel("Calibration name").fill(`${role}_a`);
    await page.getByRole("button", { name: "Write to the motors and save" }).click();
    await expect(page.getByRole("heading", { name: "Calibration saved" })).toBeVisible();
    await page.getByRole("button", { name: "Back to both arms" }).click();
    await expect(page.getByText(`Its motors hold “${role}_a”.`)).toBeVisible();
  }
  await page.getByRole("button", { name: "Next" }).click();
  await page.getByLabel("Device name").fill("bench");
  await fits(page, "save");
  await page.getByRole("button", { name: "Save device" }).click();
  await expect(page.getByText(/The device was saved/)).toBeVisible({ timeout: 30_000 });
  await expect(page).toHaveURL(/#\/home$/);
  await page.getByRole("link", { name: "Operate", exact: true }).click();
  await page.getByRole("button", { name: "Connect", exact: true }).first().click(); // never by itself
  await expect(page.getByText("Connected", { exact: true }).first()).toBeVisible();
  expect(problems).toEqual([]);
});

test("the emergency stop ends a calibration, and says that the arm is limp", async ({ page, agent }) => {
  const problems = watch(page);
  await page.goto(agent.link());
  await begin(page);
  await findPorts(page);
  await page.getByRole("button", { name: "3. Calibration" }).click();
  await toRange(page, "follower");
  await expect(page.getByRole("button", { name: "1. Ports" })).toBeDisabled();
  await page.getByRole("heading", { name: "Calibrate the follower" }).click();
  await page.keyboard.press("Space");
  await expect(page.getByRole("heading", { name: "The follower is not usable yet" })).toBeVisible();
  await expect(page.getByText("The arm is still limp. Put it down safely.")).toBeVisible();
  await page.getByRole("button", { name: "Choose a file" }).click();
  await expect(page.getByRole("button", { name: "1. Ports" })).toBeEnabled();
  expect(problems).toEqual([]);
});

test("the simulated arm works without a setup, and is there again when the setup is left", async ({ page, agent }) => {
  test.setTimeout(90_000);
  const problems = watch(page);
  await page.goto(agent.link());
  await page.getByRole("link", { name: "Operate", exact: true }).click();
  await page.getByRole("radio", { name: "Real arm" }).click();
  await expect(page.getByRole("dialog").getByText("Your arms are not set up")).toBeVisible();
  await page.getByRole("dialog").getByRole("button", { name: "Cancel" }).click();
  await page.getByRole("button", { name: "Connect", exact: true }).click();
  await expect(page.getByRole("button", { name: "Disconnect" })).toBeVisible({ timeout: 30_000 });
  await page.getByRole("link", { name: "Home", exact: true }).click();
  await begin(page); // lets the simulated arm go first
  await page.getByRole("button", { name: "Leave without saving" }).click();
  await page.getByRole("button", { name: "Leave setup" }).click();
  await expect(page).toHaveURL(/#\/home$/, { timeout: 20_000 });
  await expect(page.getByText(/Your arms are not set up/)).toBeVisible();
  expect(problems).toEqual([]);
});
