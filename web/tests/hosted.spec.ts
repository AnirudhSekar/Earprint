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
