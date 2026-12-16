import { expect, test } from "@playwright/test";

test("rescue/harm dashboard runs, exports and stops on unknown usage", async ({ page }) => {
  await page.goto("/");
  await page.getByText("Advanced", { exact: true }).click();
  await page.getByRole("navigation").getByRole("link", { name: "Rescue & Harm", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Rescue & Harm", exact: true })).toBeVisible();
  await expect(page.getByText("Synthetic only · No provider calls", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Run synthetic replay", exact: true }).click();
  const bounded = page.getByRole("table", { name: "Policy comparison" }).getByRole("row").filter({ hasText: "Conservative rescue − harm" });
  await expect(bounded).toContainText("12 / 12");
  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "Export replay JSON" }).click();
  expect((await download).suggestedFilename()).toBe("paired-gain-synthetic.json");
  await page.getByRole("combobox", { name: "Scenario", exact: true }).selectOption("unknown_usage");
  await expect(page.getByRole("heading", { name: "Replay results", exact: true })).toHaveCount(0);
  await page.getByRole("button", { name: "Run synthetic replay", exact: true }).click();
  await expect(bounded).toContainText("Unknown");
  await expect(page.getByText("Unknown source usage blocks continuation", { exact: false })).toBeVisible();
  await expect(page.getByText("888 tokens retained", { exact: false })).toBeVisible();
  await page.screenshot({ path: "../../artifacts/paired-gain-desktop.png", fullPage: true });
});

test("rescue/harm supports mobile caps and visible API errors", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/paired-gain");
  await page.getByRole("combobox", { name: "Scenario", exact: true }).selectOption("low_support");
  await page.getByRole("button", { name: "Run synthetic replay", exact: true }).click();
  await expect(page.getByRole("table", { name: "Gain estimates" })).toContainText("Insufficient support");
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await page.screenshot({ path: "../../artifacts/paired-gain-mobile.png", fullPage: true });
  await page.getByRole("combobox", { name: "Model call cap", exact: true }).selectOption("1");
  await page.route("**/api/v1/research/paired-gain/demo", route => route.fulfill({ status: 503,
    contentType: "application/json", body: JSON.stringify({ detail: "Demo temporarily unavailable" }) }));
  await page.getByRole("button", { name: "Run synthetic replay", exact: true }).click();
  await expect(page.getByRole("alert").filter({ hasText: "Demo temporarily unavailable" })).toBeVisible();
});
