import { expect, test } from "@playwright/test";

test("local chat persists context, receipts and content deletion", async ({ page }) => {
  await page.goto("/chat");
  await page.getByRole("button", { name: "New conversation", exact: true }).click();
  await page.getByRole("textbox", { name: "Message", exact: true }).fill("Hello from a browser test");
  await page.getByRole("button", { name: "Send message", exact: true }).click();
  const history = page.getByRole("region", { name: "Conversation history" });
  await expect(history.getByText("completed · Synthetic", { exact: false })).toBeVisible();
  await expect(history.getByRole("link", { name: "Inspect saved request" })).toBeVisible();
  await page.getByRole("textbox", { name: "Message", exact: true }).fill("Remember that greeting");
  await page.getByRole("button", { name: "Send message", exact: true }).click();
  await expect(history.getByRole("article")).toHaveCount(2);
  await expect(page.getByRole("button", { name: "Send message", exact: true })).toBeVisible();
  const id = await page.getByRole("combobox", { name: "Conversation", exact: true }).inputValue();
  await page.reload();
  await page.getByRole("combobox", { name: "Conversation", exact: true }).selectOption(id);
  await expect(history.getByRole("article")).toHaveCount(2);
  await page.screenshot({ path: "../../artifacts/chat-desktop.png", fullPage: true });
  await page.getByRole("button", { name: "Delete conversation", exact: true }).click();
  await page.getByRole("button", { name: "Confirm content deletion", exact: true }).click();
  await expect(history).toHaveCount(0);
});

test("mobile chat shows live cap and handles disconnected API", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/chat");
  await page.getByRole("button", { name: "New conversation", exact: true }).click();
  await page.getByRole("combobox", { name: "Execution mode", exact: true }).selectOption("live");
  await expect(page.getByRole("spinbutton", { name: "USD cap per turn" })).toHaveValue("0");
  await page.getByRole("combobox", { name: "Execution mode", exact: true }).selectOption("mock");
  await page.route("**/api/v1/conversations/*/turns", route => route.fulfill({ status: 502,
    contentType: "application/json", body: JSON.stringify({ detail: "Connection interrupted" }) }));
  await page.getByRole("textbox", { name: "Message", exact: true }).fill("Keep my draft");
  await page.getByRole("button", { name: "Send message", exact: true }).click();
  await expect(page.getByRole("alert").filter({ hasText: "Connection interrupted" })).toBeVisible();
  await expect(page.getByRole("textbox", { name: "Message", exact: true })).toHaveValue("Keep my draft");
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await page.screenshot({ path: "../../artifacts/chat-mobile.png", fullPage: true });
});
