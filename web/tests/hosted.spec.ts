import { test, expect } from "@playwright/test";
import { execFileSync } from "node:child_process";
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

test("lyrics tolerate a missed word, keep text private and require a click to share", async ({
  page,
}) => {
  await page.goto("/");
  const calls: string[] = [];
  page.on("request", (r) => calls.push(r.url()));
  await page.getByRole("button", { name: "Lyrics", exact: true }).click();
  await page.locator("input[type=file]").setInputFiles([
    {
      name: "Signal.lrc",
      mimeType: "text/plain",
      buffer: Buffer.from("[00:00.10] amber lanterns drifting along the bay"),
    },
    {
      name: "Other.txt",
      mimeType: "text/plain",
      buffer: Buffer.from("every house on this hill"),
    },
  ]);
  await expect(page.getByText("2 files · Replace")).toBeVisible();
  await page
    .getByLabel("Lyrics", { exact: true })
    .fill("Amber lanterns along the bay");
  await page.getByRole("button", { name: "Search lyrics" }).click();
  await expect(page.getByText("Signal", { exact: true })).toBeVisible();
  await expect(page.getByText("Other", { exact: true })).toHaveCount(0);
  await expect(page.getByText("Search Apple Music")).toHaveAttribute(
    "href",
    /term=Amber%20lanterns/,
  );
  expect(
    calls.filter((x) => x.includes("lanterns") || x.includes("apple.com")),
  ).toEqual([]);
});
test("dictation refuses speech engines without a local-only option", async ({
  page,
}) => {
  await page.addInitScript(() => {
    Object.defineProperty(window, "SpeechRecognition", {
      value: class {
        start() {
          throw Error("must not start");
        }
      },
    });
  });
  await page.goto("/");
  await page.getByRole("button", { name: "Lyrics", exact: true }).click();
  await page.getByText("Dictate").click();
  await expect(page.getByText(/Type the words instead/)).toBeVisible();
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
  await page.getByRole("button", { name: "Melody", exact: true }).click();
  await page.locator("input[type=file]").last().setInputFiles(tone(1.2, 1760));
  await expect(page.locator(".suggestions")).toContainText("Beacon.wav");
  await page
    .locator("input[type=file]")
    .last()
    .setInputFiles(noise(33, 0, 32000));
  await expect(page.getByRole("alert")).toContainText("6–15");
});

test("on-device speech produces an editable, opt-in search", async ({
  page,
}) => {
  await page.addInitScript(() => {
    class Local {
      processLocally = false;
      onresult: any;
      onend: any;
      start() {
        if (!this.processLocally) throw Error();
        setTimeout(() => {
          this.onresult({
            results: [[{ transcript: "rust on the instruments" }]],
          });
          this.onend();
        }, 1);
      }
    }
    Object.defineProperty(window, "SpeechRecognition", { value: Local });
  });
  await page.goto("/");
  await page.getByRole("button", { name: "Lyrics", exact: true }).click();
  await page.getByText("Dictate").click();
  const field = page.getByLabel("Lyrics", { exact: true });
  await expect(field).toHaveValue("rust on the instruments");
  await field.fill("dust on the instruments");
  await expect(page.getByRole("link", { name: "Apple Music" })).toHaveAttribute(
    "href",
    "https://music.apple.com/us/search?term=dust%20on%20the%20instruments",
  );
  await page.getByRole("button", { name: "Recording", exact: true }).click();
  await expect(page.getByText("Tap to identify")).toBeVisible();
});

test("public melody verifies descriptors without downloading acoustic shards", async ({
  page,
}) => {
  const files: string[] = [];
  page.on("request", (r) => files.push(r.url()));
  await page.goto("/");
  await page.getByRole("button", { name: "Melody", exact: true }).click();
  await page
    .locator("input[type=file]")
    .last()
    .setInputFiles(noise(5, 0, 64000));
  await expect(page.locator(".suggestions")).toContainText("Signal 000003");
  expect(files.some((s) => s.endsWith(".motion"))).toBeTruthy();
  expect(files.some((s) => s.endsWith(".bin"))).toBeFalsy();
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
