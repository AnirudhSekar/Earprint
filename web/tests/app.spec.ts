import { test, expect } from "@playwright/test";
import { execFileSync } from "node:child_process";

test.beforeEach(async ({ page, request }) => {
  await request.delete("/history");
  await page.goto("/");
  await expect(
    page.getByRole("heading", { name: "Tap to identify" }),
  ).toBeVisible();
});
test("demo visualizes the search without storing it in history", async ({
  page,
  request,
}) => {
  await page.getByText("Try demo").click();
  await expect(page.getByText(/Catalog demo · pulse/)).toBeVisible();
  for (const stage of [
    "Waveform",
    "Fourier transform",
    "Spectrogram",
    "Peaks",
    "Fingerprints",
    "Matching",
    "Offset votes",
  ]) {
    await expect(
      page.getByRole("img", { name: stage + " plot" }),
    ).toBeVisible();
    await page.locator(".scrub").press("ArrowRight");
    if (stage === "Matching")
      await expect(page.locator(".readout")).toContainText("aligned");
    await page.getByRole("button", { name: "Next step" }).click();
  }
  await expect(page.locator(".final")).toContainText("pulse.mp3");
  expect(await (await request.get("/history")).json()).toEqual([]);
});
test("invalid and silent files, mobile history and clearing", async ({
  page,
}) => {
  await page.setViewportSize({ width: 375, height: 812 });
  const input = page.locator("input[type=file]");
  await input.setInputFiles({
    name: "bad.wav",
    mimeType: "audio/wav",
    buffer: Buffer.from("not audio"),
  });
  await expect(page.getByRole("alert")).toBeVisible();
  const wav = execFileSync("ffmpeg", [
    "-v",
    "error",
    "-f",
    "lavfi",
    "-i",
    "anullsrc=r=8000:cl=mono",
    "-t",
    "2",
    "-f",
    "wav",
    "pipe:1",
  ]);
  await input.setInputFiles({
    name: "silent.wav",
    mimeType: "audio/wav",
    buffer: wav,
  });
  await expect(page.locator(".details")).toContainText("Silent recording");
  await page.getByText("Explore match").click();
  await expect(page.locator(".source")).toContainText("Latest clip");
  await page.getByRole("button", { name: /Offset votes/ }).click();
  await expect(page.locator(".readout")).toContainText("No matching offsets");
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth),
  ).toBeLessThanOrEqual(375);
  await page.getByRole("link", { name: "History", exact: true }).click();
  await page.locator(".row").click();
  await expect(page.locator(".panel")).toContainText("Silent recording");
  await page.getByText("Clear history").click();
  await page.getByText("Clear all").click();
  await expect(page.getByText("No searches yet")).toBeVisible();
});
test("simulated microphone cancels and records with adaptive mode", async ({
  page,
}) => {
  await page.getByLabel("Recognition settings").click();
  await page.getByText("3 seconds", { exact: true }).click();
  await page.getByRole("checkbox").check();
  await page.getByText("Done").click();
  await page.getByLabel("Start listening").click();
  await expect(page.getByRole("heading", { name: /Listening…/ })).toBeVisible();
  await page.getByLabel("Cancel recognition").click();
  await expect(page.getByLabel("Start listening")).toBeVisible();
  await page.getByLabel("Start listening").click();
  const response = await page.waitForResponse((r) =>
    r.url().includes("/recognize?explain=true&adaptive=true"),
  );
  expect(response.status()).toBe(200);
  await expect(page.locator(".details")).toBeVisible();
});
