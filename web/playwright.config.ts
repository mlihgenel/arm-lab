import { defineConfig } from "@playwright/test";

// Against the compiled panel and real agents with the mock device (e2e/agent.ts).
// Locally the installed Chrome is used; CI installs Playwright's Chromium. The computers of CI have
// no graphics card and few processors: they get more time, not weaker checks.
const slow = Boolean(process.env.CI);
export default defineConfig({
  testDir: "e2e",
  timeout: slow ? 180_000 : 60_000,
  expect: { timeout: slow ? 15_000 : 5_000 },
  fullyParallel: true,
  workers: slow ? 2 : 3, // each test has an agent of its own; more would compete for the processor
  reporter: "list",
  use: { actionTimeout: slow ? 30_000 : 10_000, channel: slow ? undefined : "chrome", viewport: { width: 1366, height: 768 }, trace: "retain-on-failure" },
});
