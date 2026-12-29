import { expect, test } from "@playwright/test";

test("home offers a clear demo start and keeps research controls optional", async ({ page }) => {
  await page.route("**/api/v1/conversations?kind=task", route => route.fulfill({ json: { conversations: [] } }));
  await page.route("**/api/v1/overview", route => route.fulfill({ json: {
    known_cost_micro_usd: 9000,
    live_usage: {
      request_count: { provider_reported: 0, price_estimated: 1, unresolved: 2 },
      cost_micro_usd: { provider_reported: 0, price_estimated: 1500 },
    },
  } }));
  // Other tests leave cloud models in the shared data, and the first route depends on the models.
  await page.route("**/api/v1/models", route => route.fulfill({ json: { models: [{ id: "loc:a", provider: "loc", enabled: true,
    synthetic: false, local: true, input_micro_usd_per_1k: 0, output_micro_usd_per_1k: 0 }] } }));
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("What do you want to do?");
  await expect(page.getByRole("heading", { name: "Saved tasks", exact: true })).toBeVisible();
  const usage = page.getByRole("region", { name: "Spending" });
  await expect(usage.getByText("No records", { exact: true })).toBeVisible();
  await expect(usage.getByText("$0.001500", { exact: true })).toBeVisible();
  await expect(usage.getByText("$0.009000", { exact: true })).toHaveCount(0);
  const nav = page.getByRole("navigation", { name: "Main navigation" });
  await expect(nav.getByRole("link", { name: "Home", exact: true })).toHaveAttribute("aria-current", "page");
  await expect(nav.getByRole("link", { name: "Rescue & Harm", exact: true })).not.toBeVisible();
  await nav.getByText("Advanced", { exact: true }).click();
  await expect(nav.getByRole("link", { name: "Rescue & Harm", exact: true })).toBeVisible();
  await page.screenshot({ path: "../../artifacts/cf085-home-desktop.png", fullPage: true });
  await page.getByRole("main").getByRole("link", { name: "Run a task", exact: true }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Tasks", exact: true })).toBeVisible();
  await expect(page.getByLabel("Model routing")).toHaveValue("local");
  await expect(page.getByRole("button", { name: "Workspace files", exact: true })).toBeVisible();
  await expect(page.getByLabel("Fault injection")).not.toBeVisible();
  await page.getByRole("link", { name: "Advanced runner" }).click();
  await expect(page.getByLabel("Maximum cost · USD", { exact: true })).toBeVisible();
  await page.getByText("Advanced options", { exact: true }).click();
  await expect(page.getByLabel("Fault injection")).toBeVisible();
  await page.goto("/");
  await page.getByRole("link", { name: "Try a demo", exact: true }).click();
  await expect(page.getByLabel("Model routing")).toHaveValue("demo");
});

test("mobile workspace stays readable and remembers the selected theme", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/");
  await expect(page.locator(".console")).not.toHaveClass(/light/);
  await page.getByRole("button", { name: "Use light theme", exact: true }).click();
  await expect(page.locator(".console")).toHaveClass(/light/);
  await page.reload();
  await expect(page.getByRole("button", { name: "Use dark theme", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Use dark theme", exact: true }).click();
  await page.getByRole("button", { name: "Open navigation", exact: true }).click();
  await page.getByRole("navigation").getByRole("link", { name: "Tasks", exact: true }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Tasks", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Close navigation", exact: true })).not.toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await page.screenshot({ path: "../../artifacts/cf085-task-mobile.png", fullPage: true });
  await page.goto("/");
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await page.screenshot({ path: "../../artifacts/cf085-home-mobile.png", fullPage: true });
});
