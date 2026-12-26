import { expect, test } from "./agent";

test.use({ cameras: ["wrist"] }); // a device of its own: without one there is no real arm to come from
// Runs with and without MuJoCo: without it the agent refuses before the arm moves.
test("from the connected arm to the simulation and back, in one step each", async ({ page, agent }) => {
  await page.goto(agent.link());
  await expect(page.getByText("You have control")).toBeVisible();
  await page.goto(`http://127.0.0.1:${agent.port}/#/operate`);
  const dock = page.getByRole("group", { name: "Controls" });
  const press = (name: string) => dock.getByRole("button", { name, exact: true }).click({ timeout: 20_000 });
  await press("Connect");
  await press("Save rest pose");
  await page.getByRole("dialog").getByRole("button", { name: "Save this pose" }).click();
  await press("Start teleop");
  await expect(dock.getByText("Teleop", { exact: true }).or(page.getByText("Teleop", { exact: true })).first()).toBeVisible();
  await page.waitForTimeout(1500);
  await page.getByRole("radio", { name: "Simulation" }).click();
  const question = page.getByRole("dialog");
  await expect(question.getByText(/Teleop stops first/)).toBeVisible();
  await question.getByRole("button", { name: "Move to rest and switch" }).click();
  const missing = page.getByText("Install simulation support");
  await expect(dock.getByText("Switching to simulation").or(missing).first()).toBeVisible();
  if (await missing.isVisible()) {
    await expect(dock.getByText("Switching to simulation")).toBeHidden();
    return;
  }
  await expect(page.getByRole("radio", { name: "Simulation" })).toBeChecked({ timeout: 60_000 });
  await expect(dock.getByRole("button", { name: "Start teleop" })).toBeEnabled({ timeout: 60_000 });
  await page.getByRole("radio", { name: "Real arm" }).click();
  await expect(page.getByRole("radio", { name: "Real arm" })).toBeChecked({ timeout: 30_000 });
  await expect(dock.getByRole("button", { name: "Connect" })).toBeEnabled({ timeout: 10_000 });
  await page.waitForTimeout(1000);
  await expect(page.getByText("Not connected").first()).toBeVisible(); // never by itself
});
