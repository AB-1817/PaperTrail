import { defineConfig, devices } from "@playwright/test";

/** Run through `python e2e/stack.py`, which starts the services and sets E2E_*. */
export default defineConfig({
  testDir: "./e2e",
  workers: 1,
  retries: 0,
  timeout: 180_000,
  expect: { timeout: 30_000 },
  reporter: [["list"]],
  use: {
    baseURL: process.env.E2E_BASE_URL,
    trace: "retain-on-failure",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
});
