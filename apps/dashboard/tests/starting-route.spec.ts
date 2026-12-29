import { expect, test, type Page } from "@playwright/test";

const cloud = { id: "cl:a", provider: "cl", provider_model_id: "cloud-a", tier: "medium", enabled: true, synthetic: false, local: false,
  context_limit: 8192, output_limit: 1024, input_micro_usd_per_1k: 4000, output_micro_usd_per_1k: 20000 };
const local = { ...cloud, id: "loc:a", provider: "loc", provider_model_id: "local-a", local: true, input_micro_usd_per_1k: 0, output_micro_usd_per_1k: 0 };
const free = { ...cloud, input_micro_usd_per_1k: 0, output_micro_usd_per_1k: 0 };

async function connect(page: Page, models: unknown[], limited = true) {
  await page.route("**/api/v1/models", route => route.fulfill({ json: { models } }));
  await page.route("**/api/v1/allowance", route => route.fulfill({ json: { configured: limited, day: null, uncertain_turns: [], wrap_up_fraction: 0,
    month: limited ? { kind: "month", cap_micro_usd: 5_000_000, held_micro_usd: 0, spent_micro_usd: 0, uncertain_micro_usd: 0, in_flight_micro_usd: 0, remaining_micro_usd: 5_000_000 } : null } }));
}

for (const [name, models, scope] of [["only a paid cloud model", [cloud], "cloud_and_local"], ["only a free cloud model", [free], "zero_price"],
  ["a local and a cloud model", [local, cloud], "local"]] as const) {
  test(`chat and tasks start on a connected model with ${name}`, async ({ page }) => {
    await connect(page, [...models]);
    await page.goto("/chat");
    await expect(page.getByRole("combobox", { name: "Where to run" })).toHaveValue(scope);
    await page.goto("/playground");
    await expect(page.getByLabel("Model routing")).toHaveValue(scope);
    if (scope === "cloud_and_local") await expect(page.getByLabel("USD cap")).toHaveValue("0.10");
  });
}

test("no paid cap is suggested without a monthly limit", async ({ page }) => {
  await connect(page, [cloud], false);
  await page.goto("/chat");
  await expect(page.getByRole("spinbutton", { name: "USD cap per turn" })).toHaveValue("0");
});

test("NVIDIA setup says that the key was not checked", async ({ page }) => {
  await page.route("**/api/v1/providers/preview", route => route.fulfill({ json: { health: "metadata_accessible", inference_tested: false,
    models: [{ id: "nvidia/a", context_limit: null, output_limit: null, input_usd_per_million: null, output_usd_per_million: null }] } }));
  await page.goto("/providers");
  await page.getByRole("button", { name: "NVIDIA NIM", exact: true }).click();
  await page.getByLabel("NVIDIA NIM API key").fill("test-only-ui-secret");
  await page.getByRole("button", { name: "Find models" }).click();
  await expect(page.getByText("NVIDIA lists its models without checking the key.", { exact: false })).toBeVisible();
});

test("a task waits for the model list before it can run", async ({ page }) => {
  let release = () => {};
  const held = new Promise<void>(resolve => { release = resolve; });
  await page.route("**/api/v1/models", async route => { await held; await route.fulfill({ json: { models: [free] } }); });
  await page.goto("/playground");
  await page.getByLabel("Your task").fill("Plan my day.");
  const run = page.getByRole("button", { name: "Run task", exact: true });
  await expect(run).toBeDisabled();
  release();
  await expect(run).toBeEnabled();
  await expect(page.getByLabel("Model routing")).toHaveValue("zero_price");
});
