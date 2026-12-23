import { expect, test, type Page } from "@playwright/test";

const local = { id: "local-a", provider: "ollama", provider_model_id: "local:3b", tier: "small", local: true, enabled: true, synthetic: false,
  context_limit: 32768, output_limit: 4096, input_micro_usd_per_1k: 0, output_micro_usd_per_1k: 0 };
const conversation = (turns: unknown[] = []) => ({ id: "c1", revision: turns.length, created_at: "2026-12-23T00:00:00Z", turns });

async function openChat(page: Page, saved: unknown) {
  await page.route("**/api/v1/models", route => route.fulfill({ json: { models: [local] } }));
  await page.route("**/api/v1/conversations", route => route.fulfill({ json: route.request().method() === "POST" ? conversation() : { conversations: [{ id: "c1", created_at: "2026-12-23T00:00:00Z", title: "Saved" }] } }));
  await page.route("**/api/v1/conversations/c1", route => route.fulfill({ json: saved }));
}

test("an interrupted message is explained and does not lock the chat", async ({ page }) => {
  await openChat(page, conversation([{ id: "turn-one", content: "Hello", status: "failed", request_id: null, result: null, omitted_turns: 0,
    body: { model: "computeflow/auto", max_tokens: 64, computeflow: { mode: "live" } } }]));
  await page.goto("/chat");
  await page.getByRole("combobox", { name: "Conversation", exact: true }).selectOption("c1");
  await expect(page.getByText("This message was interrupted", { exact: false })).toBeVisible();
  await expect(page.getByRole("button", { name: "Recover original turn" })).toHaveCount(0);
  await expect(page.getByLabel("Message", { exact: true })).toBeEnabled();
  await expect(page.getByRole("combobox", { name: "Where to run", exact: true })).toBeEnabled();
});

test("a USD cap typed for cloud is not sent with a local message", async ({ page }) => {
  await openChat(page, conversation());
  let sent: { computeflow: { max_cost_usd: string; provider_scope: string } } | undefined;
  await page.route("**/api/v1/conversations/c1/turns/stream", route => {
    sent = route.request().postDataJSON();
    return route.fulfill({ contentType: "text/event-stream", body: `event: done\ndata: ${JSON.stringify(conversation())}\n\n` });
  });
  await page.goto("/chat");
  const where = page.getByRole("combobox", { name: "Where to run", exact: true });
  await where.selectOption("cloud_and_local");
  await page.getByLabel("USD cap per turn").fill("5");
  await where.selectOption("local");
  await page.getByLabel("Message", { exact: true }).fill("Hello");
  await page.getByRole("button", { name: "Send message" }).click();
  await expect.poll(() => sent?.computeflow).toMatchObject({ provider_scope: "local", max_cost_usd: "0" });
});

test("a held charge can be settled as not charged or at its real cost", async ({ page }) => {
  await openChat(page, conversation());
  const level = { kind: "month", cap_micro_usd: 5_000_000, held_micro_usd: 100_000, spent_micro_usd: 0, uncertain_micro_usd: 100_000, in_flight_micro_usd: 0, remaining_micro_usd: 4_900_000 };
  let turns = [{ action_id: "chat:1", held_micro_usd: 50_000, label: "first", reason: "provider_auth_rejected" },
    { action_id: "chat:2", held_micro_usd: 50_000, label: "second", reason: null }];
  const snapshot = () => ({ configured: true, wrap_up_fraction: 0.1, month: level, day: { ...level, kind: "day" }, uncertain_turns: turns });
  const sent: unknown[] = [];
  await page.route("**/api/v1/allowance", route => route.fulfill({ json: snapshot() }));
  await page.route("**/api/v1/allowance/reconcile", route => {
    const body = route.request().postDataJSON();
    sent.push(body); turns = turns.filter(t => t.action_id !== body.action_id);
    return route.fulfill({ json: snapshot() });
  });
  await page.goto("/chat");
  await page.getByRole("combobox", { name: "Where to run", exact: true }).selectOption("cloud_and_local");
  const meter = page.getByRole("region", { name: "Monthly allowance" });
  await expect(meter).toContainText("the provider rejected the API key");
  await page.screenshot({ path: "../../artifacts/held-charges.png", fullPage: true });
  await meter.getByRole("button", { name: "Not charged" }).first().click();
  await meter.getByRole("listitem").filter({ hasText: "second" }).getByLabel("Real cost, USD").fill("0.002");
  await meter.getByRole("listitem").filter({ hasText: "second" }).getByRole("button", { name: "Save real cost" }).click();
  await expect(meter).not.toContainText("is held");
  expect(sent).toEqual([{ action_id: "chat:1", cost_usd: "0" }, { action_id: "chat:2", cost_usd: "0.002" }]);
});

test("an earlier run without usage can be counted as used", async ({ page }) => {
  let runs = [{ request_id: "old-run", created_at: "2026-12-23T00:00:00Z", unknown_calls: 1, held_tokens: 2100 }];
  await page.route("**/api/v1/workflows/models", route => route.fulfill({ json: { models: [local] } }));
  await page.route("**/api/v1/workflows/unresolved", route => route.fulfill({ json: { runs } }));
  await page.route("**/api/v1/workflows/old-run/reconcile", route => { runs = []; return route.fulfill({ json: { runs } }); });
  await page.goto("/workflow");
  await expect(page.getByText("ended without a usage report", { exact: false })).toBeVisible();
  await page.screenshot({ path: "../../artifacts/unresolved-run.png", fullPage: true });
  await page.getByRole("button", { name: "Count as used and continue" }).click();
  await expect(page.getByText("ended without a usage report", { exact: false })).toHaveCount(0);
});

test("setup and settings say that the monthly limit covers Tasks", async ({ page }) => {
  await page.goto("/settings");
  await expect(page.getByText("Applies to paid Chat messages and Tasks", { exact: false })).toBeVisible();
});
