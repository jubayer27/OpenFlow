import { expect, test } from "@playwright/test";

/** A real picture, drawn in the browser so that no file has to live in the repository. */
async function picture(page: import("@playwright/test").Page) {
  const url = await page.evaluate(() => {
    const canvas = document.createElement("canvas"); canvas.width = 600; canvas.height = 400;
    const pen = canvas.getContext("2d")!; pen.fillStyle = "#c84"; pen.fillRect(0, 0, 600, 400);
    pen.fillStyle = "#048"; pen.fillRect(200, 100, 200, 200);
    return canvas.toDataURL("image/png");
  });
  return Buffer.from(url.split(",")[1], "base64");
}

test("a pasted script and a picture become a finished video", async ({ page }) => {
  test.setTimeout(90000);
  // A closed port, so that a ComfyUI on this computer does not change the result.
  await page.request.put("/api/v1/video-tools", { data: { engine_url: "http://127.0.0.1:1", quality: "standard" } });
  await page.goto("/videos");
  await page.getByLabel("What is the video about?").fill("Why bees dance");
  await page.getByRole("button", { name: "Go step by step" }).click();
  await expect(page).toHaveURL(/\/videos\/vid-/);
  await page.getByLabel("Spoken words").fill("Bees dance to share a map.\n\nWatch the next one you meet.");
  await page.getByRole("button", { name: "Continue to your files" }).click();
  await page.locator("input[type=file]").setInputFiles([
    { name: "hive.png", mimeType: "image/png", buffer: await picture(page) },
    { name: "notes.txt", mimeType: "text/plain", buffer: Buffer.from("not a picture") },
  ]);
  await expect(page.getByRole("alert").filter({ hasText: "notes.txt" })).toContainText("cannot be used");
  await expect(page.getByRole("list", { name: "Your files" }).getByText("hive.png")).toBeVisible();
  await page.getByLabel("What is it?").selectOption("product");
  await page.getByRole("button", { name: "Continue to the scenes" }).click();
  await page.getByRole("button", { name: "Plan without AI" }).click();
  const first = page.getByRole("listitem", { name: "Scene 1" });
  await expect(first.getByLabel("Spoken words")).toHaveValue("Bees dance to share a map.");
  await expect(first.getByRole("combobox", { name: "Picture" })).toHaveValue("asset");
  await first.getByLabel("Text on screen (optional)").fill("The waggle dance");
  await page.getByRole("button", { name: "Continue to the video" }).click();
  await expect(page.getByRole("button", { name: "Install the voice" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Make the video" })).toBeDisabled();
  await page.getByText("Look and sound").click();
  await page.getByRole("combobox", { name: "Voice" }).selectOption("none");
  await page.getByLabel("Between scenes").selectOption("cut");
  await page.getByRole("button", { name: "Make the video" }).click();
  await expect(page.getByRole("heading", { name: "Your video", exact: true })).toBeVisible({ timeout: 60000 });
  await expect(page.getByRole("list", { name: "Checks" })).toContainText("No black gaps");
  // The scene edit was saved before the render, and the player can jump to a later scene.
  const parts = page.getByRole("list", { name: "Scenes in this video" }).getByRole("listitem");
  await expect(parts.first()).toContainText("The waggle dance");
  const source = await page.locator("video").getAttribute("src");
  const part = await page.request.get(source!, { headers: { Range: "bytes=100-199" } });
  expect(part.status()).toBe(206);
  expect((await part.body()).length).toBe(100);
  expect(part.headers()["content-range"]).toMatch(/^bytes 100-199\//);
  await page.getByRole("link", { name: "← All videos" }).click();
  await page.getByRole("button", { name: "Delete Why bees dance" }).click();
  await page.getByRole("button", { name: "Delete with its files" }).click();
  await expect(page.getByRole("link", { name: /Why bees dance/ })).toHaveCount(0);
});

test("a paid model shows its limit and sends it with every request", async ({ page }) => {
  await page.route("**/api/v1/models", route => route.fulfill({ json: { models: [{ id: "cloud:a", provider: "cloud",
    provider_model_id: "writer-a", tier: "small", enabled: true, synthetic: false, local: false, context_limit: 8192, output_limit: 4096,
    input_micro_usd_per_1k: 100, output_micro_usd_per_1k: 200 }] } }));
  let sent: unknown;
  await page.route("**/api/v1/video-tools/topics", route => { sent = route.request().postDataJSON();
    return route.fulfill({ json: { topics: ["How bees vote on a new home"] } }); });
  await page.goto("/videos");
  await page.getByLabel("What is the video about?").fill("bees");
  await page.getByLabel("Limit for each step, USD").fill("0.05");
  await page.getByRole("button", { name: "Suggest topics about this" }).click();
  await page.getByRole("button", { name: "How bees vote on a new home" }).click();
  await expect(page.getByLabel("What is the video about?")).toHaveValue("How bees vote on a new home");
  expect(sent).toEqual({ model: "cloud:a", usd_cap: "0.05", subject: "bees" });
});

test("one button makes the whole video, and a refused file keeps the form", async ({ page }) => {
  test.setTimeout(90000);
  await page.request.put("/api/v1/video-tools", { data: { engine_url: "http://127.0.0.1:1", quality: "standard" } });
  // Other tests leave connections behind, and no real model may be called here.
  await page.route("**/api/v1/models", route => route.fulfill({ json: { models: [] } }));
  // The voice is a large download, so this run uses a language that has none.
  await page.goto("/videos");
  await page.getByLabel("What is the video about?").fill("Bees and maps");
  await page.getByLabel("Your script").fill("Bees dance to share a map.");
  await page.getByLabel("Language").fill("Bengali");
  await page.locator("input[type=file]").setInputFiles([
    { name: "logo.png", mimeType: "image/png", buffer: await picture(page) },
    { name: "broken.png", mimeType: "image/png", buffer: Buffer.from("not a picture") },
  ]);
  await expect(page.getByLabel("What is logo.png?")).toHaveValue("logo");
  await page.getByRole("button", { name: "Make my video" }).click();
  await expect(page.getByRole("alert").filter({ hasText: "broken.png" })).toBeVisible();
  await expect(page.getByLabel("Your script")).toHaveValue("Bees dance to share a map.");
  await page.getByRole("button", { name: "Remove broken.png" }).click();
  await page.getByRole("button", { name: "Make my video" }).click();
  await expect(page).toHaveURL(/\/videos\/vid-/);
  await expect(page.getByRole("heading", { name: "Your video", exact: true })).toBeVisible({ timeout: 60000 });
  await page.getByRole("button", { name: "3 Scenes" }).or(page.getByRole("button", { name: "Scenes", exact: true })).first().click();
  await expect(page.getByRole("listitem", { name: "Scene 1" }).getByLabel("Spoken words")).toHaveValue("Bees dance to share a map.");
  // The same run can be started from the files step of a project.
  await page.getByRole("button", { name: "Your files" }).click();
  await page.getByRole("button", { name: "Make the whole video" }).click();
  await expect(page.getByRole("heading", { name: "Your video", exact: true })).toBeVisible({ timeout: 60000 });
});
