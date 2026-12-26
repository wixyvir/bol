import { defineConfig } from "@playwright/test";

// End-to-end tests run against the production setup: the Python server serving the built
// client (run `npm run build` first). CI installs Chromium with `npx playwright install`.
const port = Number(process.env.BOL_E2E_PORT ?? 8123);

export default defineConfig({
  testDir: "e2e",
  timeout: 60_000,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [["github"], ["list"]] : "list",
  use: {
    baseURL: `http://127.0.0.1:${port}`,
    trace: "retain-on-failure",
    launchOptions: {
      // WebGL without a GPU, plus an optional pre-installed browser for sandboxes.
      args: ["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"],
      ...(process.env.PW_CHROMIUM_PATH ? { executablePath: process.env.PW_CHROMIUM_PATH } : {}),
    },
  },
  webServer: {
    command: "uv run --project ../server bol-server",
    url: `http://127.0.0.1:${port}/healthz`,
    env: { BOL_PORT: String(port) },
    reuseExistingServer: false,
    timeout: 60_000,
  },
});
