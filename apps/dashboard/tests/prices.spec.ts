import { expect, test } from "@playwright/test";

test("saved prices can be changed, and a missing cache-write price is asked for", async ({ page, request }) => {
  const model = { alias: "m", provider_model_id: "maker/priced", tier: "small", context_limit: 8192, output_limit: 1024,
    input_micro_usd_per_1k: 1000, output_micro_usd_per_1k: 4000, cached_input_micro_usd_per_1k: 100, cache_write_micro_usd_per_1k: 1250,
    price_source: "https://example.invalid/fixture", price_checked_on: "2026-01-05", token_parameter: "max_tokens" };
  const created = await request.post("/api/v1/providers", { data: { name: "Price fixture", kind: "openrouter", api_key: "fixture-only-no-traffic", models: [model] } });
  expect(created.status()).toBe(201);
  const { id } = await created.json();
  try {
    await page.goto("/providers");
    const card = page.locator("section.card").filter({ has: page.getByRole("heading", { name: "Price fixture", exact: true }) });
    await expect(card.getByText("Price not re-checked in 90+ days: m.", { exact: false })).toBeVisible();
    await card.getByRole("button", { name: "Edit prices" }).click();
    await expect(card.getByLabel("Input", { exact: true })).toHaveValue("1");
    await expect(card.getByLabel("Cached input (optional)")).toHaveValue("0.1");
    await expect(card.getByLabel("Cache write", { exact: true })).toHaveValue("1.25");
    await card.getByLabel("Input", { exact: true }).fill("2");
    await card.getByLabel("Cache write", { exact: true }).fill("2.5");
    await card.getByRole("button", { name: "Save prices" }).click();
    await expect(page.getByText("Prices saved for Price fixture.")).toBeVisible();
    await expect(card.getByText("Price not re-checked", { exact: false })).toHaveCount(0);
    const rows = (await (await request.get("/api/v1/providers")).json()).providers;
    const saved = rows.find((p: { id: string }) => p.id === id).model_config[0];
    expect(saved).toMatchObject({ input_micro_usd_per_1k: 2000, output_micro_usd_per_1k: 4000, cached_input_micro_usd_per_1k: 100,
      cache_write_micro_usd_per_1k: 2500, extended_cache_write_micro_usd_per_1k: null, context_limit: 8192 });
  } finally { await request.post(`/api/v1/providers/${id}/delete`, { data: {} }); }
});

test("a model saved without a cache-write price says so, on a phone too", async ({ page }) => {
  const provider = { id: "old", name: "Old cloud", synthetic: false, local: false, enabled: true, kind: "openai", base_url: "https://api.openai.com/v1",
    health: "credential_forbidden", credential_status: "stored_encrypted", models: ["old:m"], missing_cache_write_price_models: ["m"],
    model_config: [{ alias: "m", provider_model_id: "gpt-example", input_micro_usd_per_1k: 100, output_micro_usd_per_1k: 500 }] };
  await page.route("**/api/v1/local-llms/discover", route => route.fulfill({ json: { runtimes: [] } }));
  await page.route("**/api/v1/providers", route => route.fulfill({ json: { providers: [provider] } }));
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/providers");
  await expect(page.getByText("Cache-write price missing: m.", { exact: false })).toBeVisible();
  await expect(page.getByText("Key has no permission", { exact: false })).toBeVisible();
  await page.getByRole("button", { name: "Edit prices" }).click();
  await expect(page.getByLabel("Cache write", { exact: true })).toHaveValue("");
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  if (process.env.SHOTS) await page.locator("form[aria-label='Prices for Old cloud']").screenshot({ path: `${process.env.SHOTS}/prices.png` });
});

test("a key without permission is told apart from a key that is not accepted", async ({ page }) => {
  let health = "credential_rejected";
  await page.route("**/api/v1/providers/preview", route => route.fulfill({ json: { health, models: [], inference_tested: false } }));
  await page.goto("/providers");
  await page.getByRole("button", { name: "OpenAI", exact: true }).click();
  await page.getByLabel("OpenAI API key").fill("fixture");
  await page.getByRole("button", { name: "Find models" }).click();
  await expect(page.getByText("OpenAI does not accept this key.", { exact: false })).toBeVisible();
  health = "credential_forbidden";
  await page.getByRole("button", { name: "Find models" }).click();
  await expect(page.getByText("the key has no permission to list models", { exact: false })).toBeVisible();
});
