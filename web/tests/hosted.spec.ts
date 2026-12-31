import { gzipSync } from "node:zlib";
import { test, expect } from "@playwright/test";
import { execFileSync } from "node:child_process";
const speech = "**/speech.worker-*.js";
test.beforeEach(async ({ page }) => {
  await page.route(speech, (r) =>
    r.fulfill({
      contentType: "text/javascript",
      body: 'onmessage=()=>postMessage({text:""})',
    }),
  );
});
function noise(seed: number, start: number, length: number) {
  const buffer = execFileSync("python", [
    "-c",
    `import io,sys,numpy as np,soundfile as sf
b=io.BytesIO()
x=np.random.default_rng(${seed}).normal(0,.15,64000)
sf.write(b,x[${start}:${start + length}],8000,format="WAV")
sys.stdout.buffer.write(b.getvalue())`,
  ]);
  return { name: "reference.wav", mimeType: "audio/wav", buffer };
}
test("browser preview recognizes a reference locally and rejects unrelated audio", async ({
  page,
}) => {
  const calls: string[] = [];
  page.on("request", (r) => {
    if (r.method() !== "GET" || ["xhr", "fetch"].includes(r.resourceType()))
      calls.push(r.url());
  });
  await page.goto("/");
  await page.getByText("Use my own reference").click();
  await expect(page.getByText("Add a reference clip")).toBeVisible();
  const inputs = page.locator("input[type=file]");
  await inputs.first().setInputFiles(noise(5, 0, 64000));
  await expect(page.getByText("Tap to identify")).toBeVisible();
  await inputs.last().setInputFiles(noise(5, 8000, 40000));
  await expect(page.locator(".details")).toContainText("1.00 s");
  await page.getByText("Try again").click();
  await inputs.last().setInputFiles(noise(10, 0, 40000));
  await expect(page.locator(".details")).toContainText("No match found");
  await page.getByText("Try demo").click();
  await expect(page.getByText(/Catalog demo · Synthetic noise/)).toBeVisible();
  expect(calls).toEqual([]);
});

test("progressive shards recognize a stored track and stay local", async ({
  page,
}) => {
  test.skip(!!process.env.PREVIEW_URL);
  const requests: string[] = [];
  page.on("request", (r) =>
    requests.push(r.method() + " " + new URL(r.url()).pathname),
  );
  await page.goto("/");
  const input = page.locator("input[type=file]").last();
  await input.setInputFiles(noise(5, 8000, 40000));
  await expect(page.locator(".details")).toContainText("Signal 000003");
  await expect(page.locator(".details")).toContainText("1.00 s");
  const first = requests.filter((x) => x.endsWith(".bin")).length;
  expect(first).toBeGreaterThan(0);
  expect(first).toBeLessThan(10);
  await page.reload();
  await input.setInputFiles(noise(5, 8000, 40000));
  await expect(page.locator(".details")).toContainText("Signal 000003");
  expect(requests.filter((x) => x.endsWith(".bin"))).toHaveLength(first);
  await page.getByText("Try again").click();
  await input.setInputFiles(noise(43, 0, 40000));
  await expect(page.locator(".details")).toContainText("No match found");
  expect(requests.filter((x) => x.endsWith(".bin")).length).toBeGreaterThan(
    first,
  );
  expect(requests.every((x) => x.startsWith("GET "))).toBeTruthy();
});

test("reject a corrupted catalog before voting", async ({ page }) => {
  test.skip(!!process.env.PREVIEW_URL);
  await page.route("**/*.bin", (route) => route.fulfill({ body: "invalid" }));
  await page.goto("/");
  await page
    .locator("input[type=file]")
    .last()
    .setInputFiles(noise(5, 8000, 40000));
  await expect(page.getByRole("alert")).toContainText("verification failed");
});

test("expose both IDs for indistinguishable recordings", async ({ page }) => {
  test.skip(!!process.env.PREVIEW_URL);
  await page.goto("/");
  await page
    .locator("input[type=file]")
    .last()
    .setInputFiles(noise(4, 8000, 40000));
  await page.getByText("2 equally strong matches").click();
  await expect(page.locator(".details")).toContainText("000002");
  await expect(page.locator(".details")).toContainText("000004");
});

test("catalog works with browser storage disabled", async ({ page }) => {
  test.skip(!!process.env.PREVIEW_URL);
  await page.addInitScript(() =>
    Object.defineProperty(window, "indexedDB", {
      get() {
        throw new Error("disabled");
      },
    }),
  );
  await page.goto("/");
  await page
    .locator("input[type=file]")
    .last()
    .setInputFiles(noise(5, 8000, 40000));
  await expect(page.locator(".details")).toContainText("Signal 000003");
});

test("a dropped shard request recovers once", async ({ page }) => {
  test.skip(!!process.env.PREVIEW_URL);
  let dropped = "";
  let retries = 0;
  await page.route("**/*.bin", (route) => {
    const url = route.request().url();
    if (!dropped) {
      dropped = url;
      return route.abort("failed");
    }
    if (dropped === url) retries++;
    return route.continue();
  });
  await page.goto("/");
  await page
    .locator("input[type=file]")
    .last()
    .setInputFiles(noise(5, 8000, 40000));
  await expect(page.locator(".details")).toContainText("Signal 000003");
  expect(retries).toBe(1);
});

test("library filters public metadata without downloading index partitions", async ({
  page,
}) => {
  test.skip(!!process.env.PREVIEW_URL);
  const bins: string[] = [];
  page.on("request", (r) => {
    if (r.url().endsWith(".bin")) bins.push(r.url());
  });
  await page.goto("/#library");
  const search = page.getByRole("searchbox");
  await search.fill("000003 test");
  await expect(page.locator(".song")).toHaveCount(1);
  await expect(page.locator(".song")).toHaveAttribute(
    "href",
    /musicbrainz.org\/search/,
  );
  await search.fill("not indexed");
  await expect(page.getByText("No tracks found")).toBeVisible();
  expect(bins).toEqual([]);
});

test("private multi-file import, persistent matching across chunk boundaries and deletion", async ({
  page,
}) => {
  const requests: string[] = [];
  page.on("request", (r) => {
    if (r.method() !== "GET" || r.url().includes("/catalog/"))
      requests.push(r.url());
  });
  await page.goto("/");
  await page.locator('nav a[href="#library"]').click();
  await page.getByRole("button", { name: "My library" }).click();
  const long = execFileSync("python", [
    "-c",
    `import io,sys,numpy as np,soundfile as sf
b=io.BytesIO()
x=np.random.default_rng(72).normal(0,.15,360000)
sf.write(b,x,8000,format="WAV")
sys.stdout.buffer.write(b.getvalue())`,
  ]);
  const file = { name: "test-long.wav", mimeType: "audio/wav", buffer: long };
  await page
    .locator("input[multiple]")
    .setInputFiles([noise(67, 0, 64000), file]);
  await expect(page.getByText("test-long.wav")).toBeVisible();
  await page.reload();
  await page.getByRole("button", { name: "My library" }).click();
  await expect(page.locator(".song")).toHaveCount(2);
  await page.locator(".launch").click();
  const clip = Buffer.concat([
    noise(1, 0, 40000).buffer.subarray(0, 44),
    long.subarray(44 + 28 * 16000, 44 + 33 * 16000),
  ]);
  await page
    .locator("input[type=file]")
    .last()
    .setInputFiles({ ...file, name: "excerpt.wav", buffer: clip });
  await expect(page.locator(".details")).toContainText("28.00 s");
  await expect(page.locator(".details")).toContainText("test-long.wav");
  await page.locator('nav a[href="#library"]').click();
  await page.getByRole("button", { name: "Remove test-long.wav" }).click();
  await page.getByRole("button", { name: "Remove", exact: true }).click();
  await expect(page.locator(".song")).toHaveCount(1);
  await page.locator('nav a[href="#history"]').click();
  await expect(page.getByText("No searches yet")).toBeVisible();
  expect(
    requests.filter(
      (u) =>
        !u.endsWith("/manifest.json") &&
        !u.endsWith(".json") &&
        !u.endsWith(".mapdata"),
    ),
  ).toEqual([]);
});

test("one tap transcribes the same audio and returns an editable song suggestion", async ({
  page,
}) => {
  const calls: string[] = [];
  page.on("request", (r) => calls.push(r.method() + " " + r.url()));
  await page.route(speech, (r) =>
    r.fulfill({
      contentType: "text/javascript",
      body: 'onmessage=e=>postMessage({text:e.data.length>90000?"amber lanterns along the bay":""})',
    }),
  );
  const vocab = [...Array(51).fill(""), "amber", "lantern", "along", "bay"];
  const labels = ["Test title · Test artist", ...Array(100).fill("Other")];
  const rows = new Uint16Array(labels.length * 32);
  rows.set([51, 52, 53, 54]);
  await page.route("**/words.dat", (r) =>
    r.fulfill({
      body: gzipSync(
        Buffer.concat([
          Buffer.from(JSON.stringify([vocab, labels]) + "\n"),
          Buffer.from(rows.buffer),
        ]),
      ),
    }),
  );
  await page.goto("/");
  await expect(
    page.getByRole("group", { name: "Recognition method" }),
  ).toHaveCount(0);
  await page.getByLabel("Start listening").click();
  await expect(page.locator(".suggestions > span")).toContainText(
    "Test title",
    {
      timeout: 20000,
    },
  );
  expect(
    calls.every((c) => c.startsWith("GET ") && !c.includes("lantern")),
  ).toBeTruthy();
  await page.getByText("Match your own lyric files").click();
  await page.locator(".suggestions input[type=file]").setInputFiles({
    name: "Signal.lrc",
    mimeType: "text/plain",
    buffer: Buffer.from("[00:00.10] amber lanterns drifting along the bay"),
  });
  await expect(page.locator(".suggestions > span")).toHaveText("Signal");
  await page
    .getByLabel("Lyrics", { exact: true })
    .fill("corrected phrase goes here");
  await expect(page.getByText("Search Apple Music")).toHaveAttribute(
    "href",
    /term=corrected%20phrase/,
  );
});
test("failed transcription keeps manual corrections available", async ({
  page,
}) => {
  await page.route(speech, (r) =>
    r.fulfill({
      contentType: "text/javascript",
      body: "onmessage=()=>postMessage({error:true})",
    }),
  );
  await page.goto("/");
  await page
    .locator("input[type=file]")
    .last()
    .setInputFiles(noise(57, 0, 32000));
  await expect(page.getByText(/Transcription unavailable/)).toBeVisible();
  await expect(page.getByLabel("Lyrics", { exact: true })).toBeEditable();
});
test("melody matches a private pitch contour at a different key and speed", async ({
  page,
}) => {
  const tone = (shift: number, step: number) => ({
    name: "Beacon.wav",
    mimeType: "audio/wav",
    buffer: execFileSync("python", [
      "-c",
      `
import numpy as np, soundfile as sf, io, sys
bins=np.random.default_rng(714).integers(22,50,50)
x=np.concatenate([.2*np.sin(np.arange(${step})*2*np.pi*b*${shift}/1024) for b in bins])
buf=io.BytesIO()
sf.write(buf,x,8000,format="WAV")
sys.stdout.buffer.write(buf.getvalue())`,
    ]),
  });
  await page.goto("/#library");
  await page.getByRole("button", { name: "My library", exact: true }).click();
  await page.locator("input[type=file]").last().setInputFiles(tone(1, 1600));
  await expect(page.getByText("Beacon.wav").first()).toBeVisible();
  await page.locator(".launch").click();

  await page.locator("input[type=file]").last().setInputFiles(tone(1.2, 1760));
  await expect(page.locator(".suggestions")).toContainText("Beacon.wav");
});
test("exact recordings skip the speech model and melody index", async ({
  page,
}) => {
  const files: string[] = [];
  page.on("request", (r) => files.push(r.url()));
  await page.goto("/");
  await page
    .locator("input[type=file]")
    .last()
    .setInputFiles(noise(5, 0, 64000));
  await expect(page.locator(".details")).toContainText("Signal 000003");
  expect(
    files.some((s) => /speech.worker|words.dat|\.motion$/.test(s)),
  ).toBeFalsy();
});
test("progress distinguishes catalog tracks from downloaded partitions", async ({
  page,
}) => {
  test.skip(!!process.env.PREVIEW_URL);
  let release!: () => void;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.route("**/*.bin", async (route) => {
    await gate;
    await route.continue();
  });
  await page.goto("/");
  await page
    .locator("input[type=file]")
    .last()
    .setInputFiles(noise(5, 8000, 40000));
  try {
    await expect(
      page.getByRole("heading", { name: "Searching 3 tracks" }),
    ).toBeVisible();
    await expect(
      page.getByText(/0 of 64 index partitions loaded/),
    ).toBeVisible();
  } finally {
    release();
  }
  await expect(page.locator(".details")).toContainText("Signal 000003");
});

test("ambiguous singing uses a filtered second pass and leaves corrections editable", async ({
  page,
}) => {
  await page.route(speech, (r) =>
    r.fulfill({
      contentType: "text/javascript",
      body: 'let n=0;onmessage=()=>postMessage({text:n++?"silver amber lantern":"silver amber lantern harbor bay"})',
    }),
  );
  const vocab = [
    ...Array(51).fill(""),
    "silver",
    "amber",
    "lantern",
    "harbor",
    "bay",
  ];
  const names = ["Decoy", "Confirmed", ...Array(1000).fill("Other")];
  const rows = new Uint16Array(names.length * 32);
  rows.set([51, 52, 54, 55]);
  rows.set([51, 52, 53], 32);
  await page.route("**/words.dat", (r) =>
    r.fulfill({
      body: gzipSync(
        Buffer.concat([
          Buffer.from(JSON.stringify([vocab, names]) + "\n"),
          Buffer.from(rows.buffer),
        ]),
      ),
    }),
  );
  await page.goto("/");
  await page
    .locator("input[type=file]")
    .last()
    .setInputFiles(noise(57, 0, 32000));
  const suggestion = page.locator(".suggestions > span");
  await expect(suggestion).toContainText("Confirmed");
  const text = page.getByLabel("Lyrics", { exact: true });
  await expect(text).toHaveValue("silver amber lantern harbor bay");
  await text.fill("silver amber harbor bay");
  await expect(suggestion).toContainText("Decoy");
});

test("cancel releases the recording while the word index is pending", async ({
  page,
}) => {
  await page.route(speech, (r) =>
    r.fulfill({
      contentType: "text/javascript",
      body: 'onmessage=()=>postMessage({text:"silver amber lantern"})',
    }),
  );
  let release!: () => void;
  const gate = new Promise<void>((r) => {
    release = r;
  });
  await page.route("**/words.dat", async (r) => {
    await gate;
    await r.abort();
  });
  await page.goto("/");
  const requested = page.waitForRequest("**/words.dat");
  try {
    await page
      .locator("input[type=file]")
      .last()
      .setInputFiles(noise(57, 0, 32000));
    await requested;
    await page.getByLabel("Cancel recognition").click();
    await expect(page.getByLabel("Start listening")).toBeVisible();
  } finally {
    release();
  }
});
