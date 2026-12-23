import { defineConfig } from "@playwright/test";

/** Runs against a stack that is already up: see scripts/ui_e2e.sh. */
export default defineConfig({
  testDir: "e2e",
  outputDir: `test-results/${process.env.UI_STACK ?? "default"}`,
  workers: 2,
  timeout: 30_000,
  forbidOnly: !!process.env.CI,
  reporter: "list",
  use: {
    baseURL: process.env.UI_URL ?? "http://localhost:3000",
    viewport: { width: 1440, height: 900 },
    trace: "retain-on-failure",
  },
});
