import { defineConfig } from "@playwright/test";
export default defineConfig({
  testDir: "./tests",
  workers: 1,
  timeout: 30000,
  projects: [
    { name: "local", testMatch: ["**/app.spec.ts", "**/retrieval.spec.ts"] },
    {
      name: "hosted",
      testMatch: "**/hosted.spec.ts",
      use: { baseURL: process.env.PREVIEW_URL || "http://127.0.0.1:8787" },
    },
  ],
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
  webServer: [
    {
      command: "python tests/fixture.py",
      url: "http://127.0.0.1:8786/health",
      reuseExistingServer: false,
    },
    {
      command:
        "VITE_WORDS=1 VITE_CATALOG=1 npm run build:hosted -- --outDir node_modules/.cache/test-site && python tests/catalog_fixture.py && python -m http.server 8787 --bind 127.0.0.1 --directory node_modules/.cache/test-site",
      url: "http://127.0.0.1:8787",
      reuseExistingServer: false,
    },
  ],
});
