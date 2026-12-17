import { defineConfig } from "@playwright/test";

const PORT = 7398;

export default defineConfig({
  testDir: "tests",
  fullyParallel: false,
  workers: 1,
  reporter: "list",
  use: { baseURL: `http://127.0.0.1:${PORT}`, browserName: "chromium", channel: "chrome" },
  webServer: {
    command: `uv run --project .. python -m tests.web_fixture --port ${PORT} --dist ui/dist`,
    cwd: "..",
    url: `http://127.0.0.1:${PORT}/`,
    reuseExistingServer: false,
    stdout: "ignore",
    timeout: 60_000,
  },
});
