import { expect, test } from "@playwright/test";

test("allowance meter separates held from spent and settles a held turn", async ({ page }) => {
  const level = (held: number, spent: number) => ({ kind: "month", cap_micro_usd: 5_000_000, held_micro_usd: held,
    spent_micro_usd: spent, uncertain_micro_usd: held - spent, in_flight_micro_usd: 0, remaining_micro_usd: 5_000_000 - held });
  const held = { configured: true, wrap_up_fraction: 0.1, month: level(62_000, 12_000), day: { ...level(62_000, 12_000), kind: "day", cap_micro_usd: 480_000, remaining_micro_usd: 418_000 },
    uncertain_turns: [{ action_id: "chat:1", held_micro_usd: 50_000, label: "summarise my notes" }] };
  const settled = { ...held, month: { ...level(62_000, 62_000), uncertain_micro_usd: 0 }, uncertain_turns: [] };
  await page.route("**/api/v1/models", route => route.fulfill({ json: { models: [] } }));
  await page.route("**/api/v1/allowance", route => route.fulfill({ json: held }));
  await page.route("**/api/v1/allowance/reconcile", async route => {
    expect(route.request().postDataJSON()).toEqual({ action_id: "chat:1", settle_at_reservation: true });
    await route.fulfill({ json: settled });
  });
  await page.goto("/chat");
  await page.getByRole("button", { name: "New conversation", exact: true }).click();
  await page.getByRole("combobox", { name: "Where to run", exact: true }).selectOption("cloud_and_local");

  const meter = page.getByRole("region", { name: "Monthly allowance" });
  await expect(meter).toContainText("$4.94 left of $5.00");
  await expect(meter).toContainText("$0.05 is held, not spent");
  await meter.getByRole("button", { name: "Count as spent and continue" }).click();
  await expect(meter).not.toContainText("is held");
  await expect(meter).toContainText("spent $0.06");
});
