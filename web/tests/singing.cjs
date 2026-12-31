const { chromium } = require("@playwright/test");
const { buildSync } = require("esbuild");
const { readFileSync, readdirSync } = require("node:fs");
const { execFileSync } = require("node:child_process");
async function run() {
  const localModel = process.env.VITE_SINGING === "1";
  const panel = JSON.parse(
    readFileSync(process.argv[2] || "benchmarks/singing/panel.json"),
  );
  const bundle = buildSync({
    entryPoints: ["web/tests/singing.ts"],
    bundle: true,
    write: false,
    define: {
      "import.meta.env.VITE_SINGING": JSON.stringify(localModel ? "1" : "0"),
      "import.meta.env.VITE_WORDS": '"1"',
      "import.meta.url": "location.href",
    },
  });
  const browser = await chromium.launch({ channel: "chrome" });
  try {
    const page = await browser.newPage();
    await page.goto("http://127.0.0.1:" + (localModel ? 8798 : 8796));
    await page.addScriptTag({ content: bundle.outputFiles[0].text });
    const worker = readdirSync(
      (process.env.SITE || "web/dist") + "/assets",
    ).find((x) => x.startsWith("speech.worker-") && x.endsWith(".js"));
    await page.evaluate(async (file) => {
      window.testClip = await window.setup();
      window.workerFile = "/assets/" + file;
    }, worker);
    for (const { id = "", title, frames, file } of panel) {
      const audio = execFileSync(
        "python",
        ["benchmarks/singing/audio.py", file || id],
        { maxBuffer: 3e6 },
      );
      for (let i = 0; i < audio.length / 640000; i++) {
        const bytes = audio
          .subarray(i * 640000, (i + 1) * 640000)
          .toString("base64");
        const result = await page.evaluate(
          (args) => window.testClip(...args, window.workerFile),
          [id, title, bytes],
        );
        console.log(
          JSON.stringify({
            id,
            title,
            start: i * 10,
            singing: file ? true : frames[i] >= 2,
            ...result,
          }),
        );
      }
    }
  } finally {
    await browser.close();
  }
}
run().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
