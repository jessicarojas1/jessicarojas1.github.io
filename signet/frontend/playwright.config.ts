import { defineConfig } from "@playwright/test";

// chromium, firefox or webkit (the engine of Safari). Each run needs its own empty database.
const browserName = (process.env.SIGNET_E2E_BROWSER ?? "chromium") as "chromium" | "firefox" | "webkit";

// Runs the real server, worker and database. See e2e/serve.sh for what it starts.
const port = 8766;
export default defineConfig({
  testDir: "e2e",
  workers: 1, // one story on one database, in order
  timeout: 60_000,
  forbidOnly: !!process.env.CI,
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : "list",
  use: {
    browserName,
    actionTimeout: 10_000, baseURL: `http://localhost:${port}`, locale: "en-US", timezoneId: "America/New_York",
    viewport: { width: 1280, height: 900 }, trace: "retain-on-failure", screenshot: "only-on-failure",
  },
  webServer: { command: `bash e2e/serve.sh ${port}`, url: `http://localhost:${port}/health/ready`, timeout: 60_000, gracefulShutdown: { signal: "SIGTERM", timeout: 10_000 } },
});
