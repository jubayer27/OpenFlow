import { expect, test } from "@playwright/test";

test("dashboard proxy rejects foreign origins before forwarding requests", async ({ request, baseURL }) => {
  const blockedHeaders: Record<string, string>[] = [
    { Origin: "https://attacker.invalid" },
    { "Sec-Fetch-Site": "cross-site" },
  ];
  for (const headers of blockedHeaders) {
    const response = await request.post("/api/v1/requests", {
      headers, data: { prompt: "This request must not be dispatched" },
    });
    expect(response.status()).toBe(403);
  }
  const local = await request.get("/api/v1/models", { headers: { Origin: baseURL! } });
  expect(local.ok()).toBe(true);
});

test("format failure escalates and inspection shows saved accounting", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.goto("/playground");
  await page.getByRole("button", { name: "Format & escalation" }).click();
  await page.getByRole("button", { name: "Execute request", exact: true }).click();
  await expect(page.getByText("format_valid_correctness_unmeasured", { exact: true }).first()).toBeVisible();
  await page.getByRole("link", { name: "Inspect full request" }).click();
  await expect(page.getByRole("heading", { name: "Request Inspector" })).toBeVisible();
  await expect(page.locator(".plan-model").filter({ hasText: "mock-small" })).toBeVisible();
  await expect(page.locator(".plan-model").filter({ hasText: "mock-medium" })).toBeVisible();
  await expect(page.getByText("Correctness unmeasured", { exact: true })).toBeVisible();
  await page.screenshot({ path: "../../artifacts/request-inspector.png", fullPage: true });
  expect(errors).toEqual([]);
});

test("an in-flight request can be cancelled with uncertain billing", async ({ page }) => {
  await page.goto("/playground");
  await page.getByLabel("Fault injection").selectOption("delay");
  await page.getByRole("button", { name: "Execute request", exact: true }).click();
  await expect(page.getByText("dispatch started", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Cancel request" }).click();
  await expect(page.getByText("cancelled_usage_unknown", { exact: true }).first()).toBeVisible();
  await page.getByRole("link", { name: "Inspect full request" }).click();
  await expect(page.getByText("unknown", { exact: true })).toBeVisible();
});

test("Budget Lab creates three separate inspectable outcomes", async ({ page }) => {
  await page.goto("/budget-lab");
  await page.getByRole("button", { name: "Run comparison" }).click();
  await expect(page.getByRole("link", { name: "Inspect this run" })).toHaveCount(3);
});

test("synthetic experiments validate, finish, and export a bundle", async ({ page }) => {
  await page.goto("/experiments");
  await page.getByRole("button", { name: "Validate configuration" }).click();
  await expect(page.getByText("Global cap validated", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Start synthetic run" }).click();
  await expect(page.getByText("completed", { exact: true }).first()).toBeVisible();
  await expect(page.getByText("9 / 9 items admitted", { exact: true })).toBeVisible();
  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "Export evidence bundle" }).click();
  expect((await download).suggestedFilename()).toMatch(/^experiment-.+\.json$/);
  await page.screenshot({ path: "../../artifacts/experiment-results.png", fullPage: true });
});

test("responsive console exposes mobile navigation without page overflow", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/");
  await page.getByRole("button", { name: "Open navigation" }).click();
  await page.getByRole("navigation").getByRole("link", { name: "Models", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Model Catalog", exact: true })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await page.screenshot({ path: "../../artifacts/mobile-models.png", fullPage: true });
});
