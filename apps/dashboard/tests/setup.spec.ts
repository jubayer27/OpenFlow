import { expect, test } from "@playwright/test";

test.use({ storageState: { cookies: [], origins: [] } });

const local = { id: "loc", name: "Local Ollama", synthetic: false, local: true, enabled: true, kind: "ollama",
  base_url: "http://127.0.0.1:11434/v1", health: "not_checked", credential_status: "not_required", models: ["loc:a"], model_config: [] };

test("a first visit opens setup and reaches a first message", async ({ page }) => {
  let saved: unknown[] = [];
  let limit: Record<string, unknown> = { configured: false, month: null, day: null, uncertain_turns: [] };
  await page.route("**/api/v1/local-llms/discover", route => route.fulfill({ json: { runtimes: [{ kind: "ollama", name: "Local Ollama",
    base_url: local.base_url, status: "running", models: [{ alias: "a", provider_model_id: "model-a" }, { alias: "b", provider_model_id: "model-b" }], skipped_models: ["embed-c"] }] } }));
  await page.route("**/api/v1/providers", async route => {
    if (route.request().method() === "POST") {
      const body = route.request().postDataJSON();
      expect(body.models.map((m: { provider_model_id: string }) => m.provider_model_id)).toEqual(["model-a"]);
      saved = [local];
      return route.fulfill({ status: 201, json: local });
    }
    return route.fulfill({ json: { providers: saved } });
  });
  await page.route("**/api/v1/allowance", async route => {
    if (route.request().method() === "PUT") {
      expect(route.request().postDataJSON()).toEqual({ monthly_cap_usd: "3" });
      limit = { ...limit, configured: true, month: { cap_micro_usd: 3_000_000, spent_micro_usd: 0, remaining_micro_usd: 3_000_000 } };
    }
    return route.fulfill({ json: limit });
  });
  await page.goto("/");
  await expect(page).toHaveURL(/\/setup$/);
  await expect(page.getByText("Left out because it cannot answer messages: embed-c.")).toBeVisible();
  await page.getByRole("checkbox", { name: "model-b" }).uncheck();
  await page.getByRole("button", { name: "Connect 1 model", exact: true }).click();
  await page.getByRole("button", { name: "Continue", exact: true }).click();
  await page.getByRole("button", { name: "Continue without cloud" }).click();
  await page.getByLabel("Monthly limit in USD").fill("3");
  await page.getByRole("button", { name: "Save and continue" }).click();
  await expect(page.getByText("$3.00", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Send a first message" }).click();
  await expect(page.getByRole("textbox", { name: "Message", exact: true })).not.toHaveValue("");
  await page.goto("/");
  await expect(page.getByRole("region", { name: "Setup status" })).toContainText("$3.00 left of $3.00");
});

test("skipping setup is remembered and leaves a way back", async ({ page }) => {
  await page.route("**/api/v1/providers", route => route.fulfill({ json: { providers: [] } }));
  await page.route("**/api/v1/local-llms/discover", route => route.fulfill({ json: { runtimes: [] } }));
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/");
  await expect(page.getByText("No local models found")).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await page.getByRole("button", { name: "Skip setup" }).click();
  await expect(page.getByRole("link", { name: "Start quick setup" })).toBeVisible();
  await page.reload();
  await expect(page.getByRole("link", { name: "Start quick setup" })).toBeVisible();
});

test("cloud setup lists models for a key and keeps the key out of the page", async ({ page }) => {
  await page.route("**/api/v1/providers/preview", route => route.fulfill({ json: { health: "metadata_accessible", inference_tested: false, models: [
    { id: "vendor/model", context_limit: 8192, output_limit: 1024, input_usd_per_million: "0.07", output_usd_per_million: "0.6" }] } }));
  let body: Record<string, unknown> | undefined;
  await page.route("**/api/v1/providers", async route => {
    if (route.request().method() !== "POST") return route.fulfill({ json: { providers: [] } });
    body = route.request().postDataJSON();
    return route.fulfill({ status: 201, json: {} });
  });
  await page.goto("/providers");
  await page.getByRole("button", { name: "OpenRouter", exact: true }).click();
  await page.getByLabel("OpenRouter API key").fill("test-only-ui-secret");
  await page.getByRole("button", { name: "Find models" }).click();
  await page.getByLabel("Model", { exact: true }).fill("vendor/model");
  await expect(page.getByLabel("Context size, tokens")).toHaveValue("8192");
  // No cache-write price was advertised, so it is asked for, and the form cannot be sent without it.
  const write = page.getByLabel("Cache-write price, USD per 1M tokens");
  await expect(write).toHaveValue("");
  expect(await write.evaluate((field: HTMLInputElement) => field.checkValidity())).toBe(false);
  await page.getByRole("button", { name: "None listed: use the input price" }).click();
  await expect(write).toHaveValue("0.07");
  await page.getByRole("button", { name: "Connect OpenRouter" }).click();
  await expect(page.getByText("OpenRouter connected.")).toBeVisible();
  expect(body).toMatchObject({ kind: "openrouter", models: [{ provider_model_id: "vendor/model", input_micro_usd_per_1k: 70, output_micro_usd_per_1k: 600, cache_write_micro_usd_per_1k: 70 }] });
  expect(await page.content()).not.toContain("test-only-ui-secret");
});

test("the dashboard saves a monthly limit through the real API", async ({ page, request }) => {
  await page.goto("/settings");
  await page.getByLabel("Limit in USD").fill("4");
  await page.getByRole("button", { name: "Save limit" }).click();
  await expect(page.getByText("Limit saved.")).toBeVisible();
  expect((await (await request.get("/api/v1/allowance")).json()).month.cap_micro_usd).toBe(4_000_000);
});

test("a slow load does not erase a limit being typed", async ({ page }) => {
  let release = () => {};
  const held = new Promise<void>(resolve => { release = resolve; });
  await page.route("**/api/v1/allowance", async route => { await held; await route.fulfill({ json: { month: null } }); });
  await page.goto("/settings");
  await page.getByLabel("Limit in USD").fill("4");
  const loaded = page.waitForResponse("**/api/v1/allowance");
  release();
  await loaded;
  await page.waitForTimeout(200);
  await expect(page.getByLabel("Limit in USD")).toHaveValue("4");
});
