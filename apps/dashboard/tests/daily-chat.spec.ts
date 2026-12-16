import { expect, test } from "@playwright/test";

test("daily chat submits one budgeted call and shows observed cost provenance", async ({ page }) => {
  await page.route("**/api/v1/models", route => route.fulfill({ json: { models: [] } }));
  await page.goto("/chat");
  await page.getByRole("button", { name: "New conversation", exact: true }).click();
  await page.getByRole("combobox", { name: "Where to run", exact: true }).selectOption("local");

  await page.getByText("Options", { exact: true }).click();
  const daily = page.getByRole("button", { name: "Daily · One call", exact: true });
  await expect(daily).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByRole("spinbutton", { name: "USD cap per turn" })).toHaveCount(0);
  await page.route("**/api/v1/conversations/*/turns/stream", async route => {
    const body = route.request().postDataJSON();
    expect(body.computeflow).toMatchObject({
      mode: "live", policy: "computeflow-v0", routing_priority: "cost",
      max_cost_usd: "0", max_model_calls: 1, provider_scope: "local",
    });
    expect(body.model).toBe("computeflow/auto");
    const id = new URL(route.request().url()).pathname.split("/").at(-3);
    const turn = {
      id: body.turn_id, body, content: body.content, status: "completed", request_id: null,
      omitted_turns: 0,
      result: {
        status: "completed", answer: "Local draft", cost_micro_usd: null, cost_basis: "unknown",
        usage: null, budget: { model_calls: 1 }, stop_reason: "completed",
        final_plan: { model_id: "test-local", selection_basis: "lowest_estimated_cost_among_feasible_models" },
      },
    };
    const conv = { id, revision: 1, turns: [turn] };
    await route.fulfill({ contentType: "text/event-stream", body: `event: done\ndata: ${JSON.stringify(conv)}\n\n` });
  });
  await page.getByRole("textbox", { name: "Message", exact: true }).fill("Draft my weekly status update.");
  await page.getByRole("button", { name: "Send message", exact: true }).click();
  await expect(page.getByText("Local draft", { exact: true })).toBeVisible();
  await expect(page.getByText("Conversation API costs · 1 unresolved", { exact: true })).toBeVisible();
  await expect(page.getByText("Cost unresolved", { exact: true })).toBeVisible();
});


test("mixed provider routing requires a positive per-turn cap", async ({ page }) => {
  await page.route("**/api/v1/models", route => route.fulfill({ json: { models: [] } }));
  await page.goto("/chat");
  const scope = page.getByRole("combobox", { name: "Where to run", exact: true });
  await expect(scope).toHaveValue("demo");
  await scope.selectOption("cloud_and_local");
  const message = page.getByRole("textbox", { name: "Message", exact: true });
  await message.fill("Keep this request within its cap.");
  await message.press("Enter");
  await expect(page.getByRole("alert").filter({ hasText: "Set a positive USD cap" })).toBeVisible();
  await expect(message).toHaveValue("Keep this request within its cap.");
});


test("per-message model picker supports low-confidence escalation and local context warnings", async ({ page }) => {
  await page.route("**/api/v1/models", route => route.fulfill({
    json: {
      models: [
        {
          id: "loc:0.8b", provider: "loc", provider_model_id: "qwen3.5:0.8b", tier: "small",
          enabled: true, synthetic: false, local: true, context_limit: 4096, output_limit: 2048,
          input_micro_usd_per_1k: 0, output_micro_usd_per_1k: 0, price_snapshot_id: "p1",
          supports_tools: false, supports_schema: false,
        },
        {
          id: "loc:4b", provider: "loc", provider_model_id: "qwen3.5:4b", tier: "large",
          enabled: true, synthetic: false, local: true, context_limit: 32768, output_limit: 4096,
          input_micro_usd_per_1k: 0, output_micro_usd_per_1k: 0, price_snapshot_id: "p1",
          supports_tools: false, supports_schema: false,
        },
      ],
    },
  }));
  await page.goto("/chat");
  await page.getByRole("button", { name: "New conversation", exact: true }).click();
  await page.getByRole("combobox", { name: "Target model", exact: true }).selectOption("loc:0.8b");
  await page.getByText("Options", { exact: true }).click();
  const escCheck = page.getByRole("checkbox", { name: /Escalate on low confidence/ });
  await escCheck.check();

  // Filling >7,500 chars (~2,200 prompt tokens + 2,048 output cap > 4,096 context_limit) triggers context warning
  await page.getByRole("textbox", { name: "Message", exact: true }).fill("a".repeat(8000));
  await expect(page.getByText(/Context warning.*exceeds the local model context limit/)).toBeVisible();

  await page.route("**/api/v1/conversations/*/turns/stream", async route => {
    const body = route.request().postDataJSON();
    expect(body.model).toBe("loc:0.8b");
    expect(body.computeflow).toMatchObject({
      mode: "live",
      max_model_calls: 2,
      escalate_on_low_confidence: true,
    });
    const id = new URL(route.request().url()).pathname.split("/").at(-3);
    const conv = {
      id,
      revision: 1,
      turns: [{
        id: body.turn_id, body, content: body.content, status: "completed", request_id: null, omitted_turns: 0,
        result: {
          status: "completed", answer: "Escalated answer", cost_micro_usd: 0, cost_basis: "user_price_estimate",
          usage: { input_tokens: 100, output_tokens: 20 }, budget: { model_calls: 2, usage_status: "known" },
          stop_reason: "completed", final_plan: { model_id: "loc:4b", selection_basis: "escalated" },
        },
      }],
    };
    await route.fulfill({ contentType: "text/event-stream", body: `event: done\ndata: ${JSON.stringify(conv)}\n\n` });
  });
  await page.getByRole("textbox", { name: "Message", exact: true }).fill("Solve carefully.");
  await page.getByRole("button", { name: "Send message", exact: true }).click();
  await expect(page.getByText("Escalated answer", { exact: true })).toBeVisible();
});
