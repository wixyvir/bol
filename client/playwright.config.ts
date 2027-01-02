import { defineConfig } from "@playwright/test";

// End-to-end tests run against the production setup: the Python server serving the built
// client (run `npm run build` first). CI installs Chromium with `npx playwright install`.
const port = Number(process.env.BOL_E2E_PORT ?? 8123);
/** A second server whose rounds have bots and voice, driven by tools/fake_llm.py. */
export const botsPort = port + 1;
const fakeLlmPort = port + 2;
/** A third one that asks for a password to create a room. */
export const lockedPort = port + 3;
export const roomPassword = "open sesame";

export default defineConfig({
  testDir: "e2e",
  // Every page renders the forest without a GPU. Side by side they starve each other, to the
  // point where a key is let go a second late, so CI runs one test at a time.
  timeout: 120_000,
  expect: { timeout: 15_000 },
  ...(process.env.CI ? { workers: 1 } : {}),
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [["github"], ["list"]] : "list",
  use: {
    baseURL: `http://127.0.0.1:${port}`,
    trace: "retain-on-failure",
    launchOptions: {
      // WebGL without a GPU, a microphone without a sound card, plus an optional pre-installed browser for sandboxes.
      args: [
        "--use-gl=angle",
        "--use-angle=swiftshader",
        "--enable-unsafe-swiftshader",
        "--host-resolver-rules=MAP bol.test 127.0.0.1", // plain HTTP that is not localhost
        "--use-fake-device-for-media-stream", // a microphone that beeps
        "--use-fake-ui-for-media-stream", // and that needs no permission: headless Chromium cannot ask
      ],
      ...(process.env.PW_CHROMIUM_PATH ? { executablePath: process.env.PW_CHROMIUM_PATH } : {}),
    },
  },
  webServer: [
    {
      command: "uv run --project ../server bol-server",
      url: `http://127.0.0.1:${port}/healthz`,
      // An empty key beats a real one in a developer's .env: no bots, no paid calls.
      env: { BOL_PORT: String(port), LLM_API_KEY: "", VOICE_API_KEY: "", BOL_ROOM_PASSWORD: "" },
      reuseExistingServer: false,
      timeout: 60_000,
    },
    {
      command: "uv run --project ../server bol-server",
      url: `http://127.0.0.1:${lockedPort}/healthz`,
      env: { BOL_PORT: String(lockedPort), LLM_API_KEY: "", VOICE_API_KEY: "", BOL_ROOM_PASSWORD: roomPassword },
      reuseExistingServer: false,
      timeout: 60_000,
    },
    {
      command: "uv run --project ../server python ../tools/fake_llm.py",
      url: `http://127.0.0.1:${fakeLlmPort}/healthz`,
      env: { FAKE_LLM_PORT: String(fakeLlmPort) },
      reuseExistingServer: false,
      timeout: 60_000,
    },
    {
      command: "uv run --project ../server bol-server",
      url: `http://127.0.0.1:${botsPort}/healthz`,
      env: {
        BOL_PORT: String(botsPort),
        BOL_ROOM_PASSWORD: "",
        BOL_BOT_COUNT: "3",
        BOL_BOT_DEBUG: "true",
        BOL_CHAT_RADIUS: "60", // so the test can talk to a bot wherever it wanders
        LLM_BASE_URL: `http://127.0.0.1:${fakeLlmPort}/v1`,
        LLM_API_KEY: "fake",
        VOICE_BASE_URL: `http://127.0.0.1:${fakeLlmPort}/v1`,
        VOICE_API_KEY: "fake",
        LLM_LOG_PATH: "",
      },
      reuseExistingServer: false,
      timeout: 60_000,
    },
  ],
});
