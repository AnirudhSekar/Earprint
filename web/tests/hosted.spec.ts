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
