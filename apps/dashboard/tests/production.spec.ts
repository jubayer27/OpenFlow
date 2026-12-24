import { expect, test } from "@playwright/test";

const ollama = { id: "loc", name: "Local Ollama", synthetic: false, local: true, enabled: true, kind: "ollama",
  base_url: "http://127.0.0.1:11434/v1", health: "not_checked", credential_status: "not_required", models: ["loc:a"],
  model_config: [{ alias: "a", provider_model_id: "model-a" }] };

test("a model downloaded later can be added to a connected runtime", async ({ page }) => {
  let saved = ollama;
  await page.route("**/api/v1/local-llms/discover", route => route.fulfill({ json: { runtimes: [{ kind: "ollama", name: "Local Ollama",
    base_url: ollama.base_url, status: "running", skipped_models: [],
    models: [{ alias: "a", provider_model_id: "model-a" }, { alias: "a", provider_model_id: "Model/A" }] }] } }));
  await page.route("**/api/v1/providers", route => route.fulfill({ json: { providers: [saved] } }));
  await page.route("**/api/v1/providers/loc", route => {
    expect(route.request().method()).toBe("PATCH");
    const added = route.request().postDataJSON().add_models;
    expect(added).toEqual([{ alias: "a-2", provider_model_id: "Model/A" }]);
    saved = { ...ollama, models: ["loc:a", "loc:a-2"], model_config: [...ollama.model_config, ...added] };
    return route.fulfill({ json: saved });
  });
  await page.goto("/providers");
  await expect(page.getByText("Its models are ready to use. These are new:")).toBeVisible();
  await page.getByRole("button", { name: "Add 1 model" }).click();
  await expect(page.getByText("Its models are ready to use.", { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Add 1 model" })).toHaveCount(0);
});

test("deleting a provider asks first", async ({ page }) => {
  let providers: unknown[] = [{ ...ollama, id: "cloud", name: "My cloud", local: false, kind: "openai", base_url: "https://api.openai.com/v1" }];
  await page.route("**/api/v1/local-llms/discover", route => route.fulfill({ json: { runtimes: [] } }));
  await page.route("**/api/v1/providers", route => route.fulfill({ json: { providers } }));
  await page.route("**/api/v1/providers/cloud/delete", route => { providers = []; return route.fulfill({ json: { deleted: true } }); });
  await page.goto("/providers");
  await page.getByRole("button", { name: "Delete", exact: true }).click();
  await expect(page.getByText("Delete My cloud and its saved key? Past costs stay in your records.", { exact: false })).toBeVisible();
  await page.getByRole("button", { name: "Keep it" }).click();
  await expect(page.getByRole("heading", { name: "My cloud" })).toBeVisible();
  await page.getByRole("button", { name: "Delete", exact: true }).click();
  await page.getByRole("button", { name: "Delete My cloud" }).click();
  await expect(page.getByText("My cloud deleted.")).toBeVisible();
  await expect(page.getByRole("heading", { name: "My cloud" })).toHaveCount(0);
});

test("a message waits for the model list instead of going to the demo", async ({ page }) => {
  let release = () => {};
  const held = new Promise<void>(resolve => { release = resolve; });
  await page.route("**/api/v1/models", async route => { await held; await route.fulfill({ json: { models: [{ id: "loc:a", provider: "loc",
    provider_model_id: "model-a", tier: "small", enabled: true, synthetic: false, local: true, context_limit: 8192, output_limit: 1024,
    input_micro_usd_per_1k: 0, output_micro_usd_per_1k: 0 }] } }); });
  await page.goto("/chat");
  await page.getByRole("textbox", { name: "Message", exact: true }).fill("Hello");
  await expect(page.getByRole("button", { name: "Send message" })).toBeDisabled();
  release();
  await expect(page.getByRole("button", { name: "Send message" })).toBeEnabled();
  await expect(page.getByRole("combobox", { name: "Where to run" })).toHaveValue("local");
});

test("all saved content can be deleted from settings", async ({ page }) => {
  // Mocked, because the other tests share this installation's saved data.
  await page.route("**/api/v1/saved-data/delete", route => {
    expect(route.request().postDataJSON()).toEqual({ confirm: "delete all saved content" });
    return route.fulfill({ json: { deleted: true, conversations: 2, compacted: true } });
  });
  await page.goto("/settings");
  await page.getByRole("button", { name: "Delete all chats, tasks and results" }).click();
  await expect(page.getByText("This cannot be undone.", { exact: false })).toBeVisible();
  await page.getByRole("button", { name: "Delete everything" }).click();
  await expect(page.getByText("Deleted. 2 saved conversations were removed.")).toBeVisible();
});

test("pages send protective headers and load without policy errors", async ({ page }) => {
  const errors: string[] = [];
  page.on("console", message => { if (/Content Security Policy/i.test(message.text())) errors.push(message.text()); });
  for (const path of ["/", "/chat", "/playground", "/workflow", "/agent", "/settings"]) {
    const response = await page.goto(path);
    expect(response?.headers()["content-security-policy"]).toContain("frame-ancestors 'none'");
    expect(response?.headers()["x-content-type-options"]).toBe("nosniff");
    await expect(page.locator("main")).toBeVisible();
  }
  expect(errors).toEqual([]);
});
