import { defineConfig, devices } from "@playwright/test";

import { BASE_URL } from "./tests/support/env";

const isCI = !!process.env.CI;

// The tests need the running stack: see tests/compose.yml.
export default defineConfig({
  testDir: "./tests/e2e",
  outputDir: "./test-results",
  globalSetup: "./tests/global-setup.ts",
  fullyParallel: true,
  forbidOnly: isCI,
  retries: isCI ? 2 : 0,
  workers: isCI ? 1 : undefined,
  reporter: isCI ? [["github"], ["html", { open: "never" }]] : "list",
  use: {
    baseURL: BASE_URL,
    trace: "on-first-retry",
    screenshot: "only-on-failure",
  },
  projects: [
    {
      name: "chromium",
      use: { ...devices["Desktop Chrome"] },
      testIgnore: /keycloak-jobs/,
    },
    {
      // Stops Keycloak, so nothing else may run then.
      name: "keycloak-jobs",
      use: { ...devices["Desktop Chrome"] },
      testMatch: /keycloak-jobs/,
      dependencies: ["chromium"],
    },
  ],
});
