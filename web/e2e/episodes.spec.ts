import type { Page } from "@playwright/test";
import { expect, test, type Agent } from "./agent";

const LENGTHS = [20, 30, 150];

/** The frame of the shared file that a camera shows, by its grey (tests/episode_fixture.py). */
const shown = (page: Page) => page.evaluate(() => [...document.querySelectorAll("video")].map((video) => {
  const canvas = Object.assign(document.createElement("canvas"), { width: 8, height: 8 });
  const pen = canvas.getContext("2d")!;
  pen.drawImage(video, 0, 0, 8, 8);
  return pen.getImageData(4, 4, 1, 1).data[0]!;
}));
const grey = (frame: number, camera: number) => 16 + (frame * 7 + camera * 100) % 208;
const slider = (page: Page) => page.getByRole("slider", { name: "Time" });
async function bothShow(page: Page, frame: number, before: number) {
  await expect(slider(page)).toHaveValue(String(frame));
  await expect(async () => {
    const greys = await shown(page);
    expect(greys).toHaveLength(2);
    greys.forEach((level, camera) => expect(Math.abs(level - grey(before + frame, camera))).toBeLessThan(4));
  }).toPass({ timeout: 5000 });
}

async function open(page: Page, agent: Agent, episode: number, lengths = LENGTHS) {
  test.skip(!agent.dataset("pencil", lengths), "LeRobot's packages are not installed");
  const listed = page.waitForResponse((answer) => new URL(answer.url()).pathname === "/api/datasets");
  await page.goto(agent.link());
  await page.getByText("You have control").waitFor();
  await page.goto(`http://127.0.0.1:${agent.port}/#/record`);
  const { datasets } = await (await listed).json() as { datasets: { dataset_id: string }[] };
  await page.goto(`http://127.0.0.1:${agent.port}/#/datasets/${encodeURIComponent(datasets[0]!.dataset_id)}/episodes/${episode}`);
  await expect(page.locator("video")).toHaveCount(2, { timeout: 30_000 });
}

test("both cameras, the time and the charts show the same frame of the right episode", async ({ page, agent }) => {
  await open(page, agent, 2);
  await bothShow(page, 0, 20);
  // On a small laptop the cameras and the arm stand side by side, with the charts below in view.
  const tops = await page.locator("[data-clip], [data-arm]").evaluateAll((all) => all.map((one) => one.getBoundingClientRect().top));
  expect(tops).toHaveLength(3);
  expect(new Set(tops).size).toBe(1);
  await expect(page.getByRole("figure", { name: "Gripper" })).toBeInViewport({ ratio: 1 });
  await slider(page).press("End");
  await bothShow(page, 29, 20);
  for (const frame of [28, 27, 26]) {
    await slider(page).press("ArrowLeft");
    await bothShow(page, frame, 20);
  }
  await expect(page.getByRole("figure", { name: "Gripper" })).toContainText("26.0%"); // the command is the frame number
  await page.keyboard.press("ArrowDown");
  await expect(page.getByRole("heading", { name: "Episode 3" })).toBeVisible();
  await expect(page.locator("video")).toHaveCount(2, { timeout: 30_000 });
  await bothShow(page, 0, 50);
  // To the dataset's page and back.
  await page.getByRole("link", { name: "Delete episode…" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByRole("button", { name: "3", exact: true })).toHaveAttribute("aria-pressed", "true");
  await dialog.getByRole("button", { name: "Cancel" }).click();
  await expect(dialog).toHaveCount(0);
  const first = page.getByRole("link", { name: "Watch episode 1" });
  await expect(first.locator("video")).toHaveCount(1, { timeout: 30_000 });
  await first.click();
  await expect(page.getByRole("heading", { name: "Episode 1" })).toBeVisible();
});

test("an episode plays at its speed, stays together and stops at its end", async ({ page, agent }) => {
  await open(page, agent, 3);
  await page.locator("video").nth(1).evaluate((video: HTMLVideoElement) => new Promise((done) => {
    if (video.readyState >= 4) done(0); else video.addEventListener("canplaythrough", done, { once: true });
  }));
  const began = Date.now();
  await page.keyboard.press("k");
  const apart: number[] = [];
  while (await slider(page).inputValue() !== "149") {
    apart.push(await page.evaluate(() => {
      const [one, two] = document.querySelectorAll("video");
      return Math.abs(one!.currentTime - two!.currentTime);
    }));
    expect(Date.now() - began).toBeLessThan(15_000);
  }
  const took = (Date.now() - began) / 1000;
  expect(took).toBeGreaterThan(4.5);
  expect(took).toBeLessThan(8); // 5 s
  expect(apart.toSorted((a, b) => a - b)[Math.floor(apart.length * 0.9)]).toBeLessThan(0.1);
  await expect(page.getByRole("button", { name: "Play" })).toBeVisible();
  await bothShow(page, 149, 50);
});

test("nothing is wider than a small window, and E-STOP stays in reach", async ({ page, agent }, info) => {
  await open(page, agent, 2);
  await page.setViewportSize({ width: 500, height: 850 });
  await bothShow(page, 0, 20);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(500);
  await page.screenshot({ path: info.outputPath("narrow.png"), fullPage: true });
  await page.getByRole("figure", { name: "Gripper" }).scrollIntoViewIfNeeded();
  await expect(page.getByRole("button", { name: "E-STOP" })).toBeInViewport();
});

test("an episode far down the list is shown in it, and the page stays where it is", async ({ page, agent }) => {
  await open(page, agent, 38, Array.from({ length: 40 }, () => 6));
  const scrolled = () => page.evaluate(() => [...document.querySelectorAll("*")].filter((one) => one.scrollTop > 0).map((one) => one.ariaLabel ?? one.tagName));
  for (const number of [38, 39]) {
    await expect(page.getByRole("button", { name: new RegExp(`^Episode ${number}`) })).toBeInViewport({ ratio: 1 });
    expect(await scrolled()).toEqual(["Episodes"]); // the list alone
    await page.keyboard.press("ArrowDown");
  }
});

test("Next goes back up to an episode and shows the whole line of it", async ({ page, agent }) => {
  const labels = [4, 38].map((episode) => ({ episode, verdict: "failed", why: null, seen: "The pencil is on the table." }));
  await page.route("**/api/assistant/proposals", (route) => {
    const dataset_id = decodeURIComponent(/datasets\/([^/]+)\/episodes/.exec(page.url())?.[1] ?? "");
    return route.fulfill({ json: { proposals: [{ id: "one", kind: "episode_labels", by: "Claude", created_at: 1, reason: "Looked.", dataset: "pencil", dataset_id, labels, episodes: null, problem: null }] } });
  });
  await open(page, agent, 38, Array.from({ length: 40 }, () => 6));
  await expect(page.getByText("2 to look at")).toBeInViewport();
  await page.getByRole("button", { name: "Next", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Episode 4" })).toBeVisible();
  await expect(page.getByRole("button", { name: /^Episode 4 / })).toBeInViewport({ ratio: 1 });
  await expect(page.getByText("The pencil is on the table.")).toBeVisible();
});
