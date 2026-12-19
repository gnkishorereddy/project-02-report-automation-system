import { defineConfig, devices } from "@playwright/test";

export default defineConfig({
  testDir: "./e2e",
  timeout: 45000,
  use: {
    baseURL: "http://127.0.0.1:58112",
    trace: "retain-on-failure",
    launchOptions: process.env.WORKBENCH_CHROME ? { executablePath: process.env.WORKBENCH_CHROME } : {},
  },
  projects: [
    { name: "desktop", use: { ...devices["Desktop Chrome"] }, testMatch: /desktop\.spec\.ts$/ },
    { name: "mobile", use: { ...devices["Pixel 7"], defaultBrowserType: "chromium" }, testMatch: /mobile\.spec\.ts$/ },
  ],
  webServer: {
    command: process.env.WORKBENCH_TEST_PYTHON
      ? '"' + process.env.WORKBENCH_TEST_PYTHON + '" tests/workbench_server.py'
      : "uv run --no-project python tests/workbench_server.py",
    cwd: "..",
    url: "http://127.0.0.1:58112/ready",
    timeout: 25000,
    reuseExistingServer: false,
  },
});
