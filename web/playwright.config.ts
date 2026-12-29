import { defineConfig } from "@playwright/test";
export default defineConfig({
  testDir: "./tests",
  workers: 1,
  timeout: 30000,
  use: {
    baseURL: "http://127.0.0.1:8786",
    reducedMotion: "reduce",
    launchOptions: {
      channel: "chrome",
      args: [
        "--use-fake-device-for-media-stream",
        "--use-fake-ui-for-media-stream",
      ],
    },
  },
  webServer: {
    command: "python tests/fixture.py",
    url: "http://127.0.0.1:8786/health",
    reuseExistingServer: false,
  },
});
