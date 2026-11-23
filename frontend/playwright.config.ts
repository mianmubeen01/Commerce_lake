import { defineConfig, devices } from "@playwright/test";

/**
 * Browser tests against a RUNNING stack (make up + make demo-users + the web app).
 *   npm run test:e2e              all specs
 *   npm run demo:record           records the demo walkthrough video (docs/demo/)
 * APP_URL defaults to http://localhost:3001.
 */
export default defineConfig({
  testDir: "./e2e",
  timeout: 45_000,
  expect: { timeout: 10_000 },
  fullyParallel: false,
  workers: 1,
  reporter: [["list"]],
  use: {
    baseURL: process.env.APP_URL ?? "http://localhost:3001",
    viewport: { width: 1440, height: 900 },
    trace: "retain-on-failure",
  },
  projects: [
    { name: "app", testMatch: /.*\.spec\.ts/, testIgnore: /demo\.spec\.ts/, use: { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 900 } } },
    { name: "demo", testMatch: /demo\.spec\.ts/, use: { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 900 }, video: { mode: "on", size: { width: 1440, height: 900 } } } },
  ],
});
