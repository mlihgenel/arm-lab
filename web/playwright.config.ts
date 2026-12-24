import { defineConfig } from "@playwright/test";

// Against the compiled panel and real agents with the mock device (e2e/agent.ts).
// Locally the installed Chrome is used; CI installs Playwright's Chromium.
export default defineConfig({
  testDir: "e2e",
  timeout: 60_000,
  fullyParallel: true,
  workers: 3, // each test has an agent of its own; more would compete for the processor
  reporter: "list",
  use: { actionTimeout: 10_000, channel: process.env.CI ? undefined : "chrome", viewport: { width: 1366, height: 768 }, trace: "retain-on-failure" },
});
