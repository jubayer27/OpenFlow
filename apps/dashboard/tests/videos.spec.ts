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
  test.setTimeout(180000);
  // A closed port and no photo search, so that neither this computer nor the internet changes the result.
  await page.request.put("/api/v1/video-tools", { data: { engine_url: "http://127.0.0.1:1", quality: "standard", stock: false } });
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
  // Any scene can become another graphic, with its own rows.
  const second = page.getByRole("listitem", { name: "Scene 2" });
  await second.getByRole("combobox", { name: "Picture" }).selectOption("graphic");
  await second.getByLabel("Design").selectOption("steps");
  await second.getByLabel("Text 1").fill("Sit still");
  await second.getByLabel("Text 2").fill("Watch her turn");
  await second.getByLabel("Symbol 2").fill("bee");
  await expect(second.getByRole("button", { name: "Delete row 1" })).toHaveCount(0);
  await page.getByRole("button", { name: "Continue to the video" }).click();
  await expect(page.getByRole("button", { name: "Install the voice" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Make the video" })).toBeDisabled();
  await page.getByText("Look and sound").click();
  await page.getByRole("combobox", { name: "Voice" }).selectOption("none");
  await page.getByLabel("Between scenes").selectOption("cut");
  await page.getByRole("combobox", { name: "Design" }).selectOption("vivid");
  await page.getByRole("combobox", { name: "Music" }).selectOption("calm");
  await page.getByLabel(/Sound effects/).fill("60");
  await page.getByRole("button", { name: "Make the video" }).click();
  await expect(page.getByRole("heading", { name: "Your video", exact: true })).toBeVisible({ timeout: 120000 });
  await expect(page.getByRole("list", { name: "Checks" })).toContainText("No black gaps");
  // The scene edit was saved before the render, and the player can jump to a later scene.
  const parts = page.getByRole("list", { name: "Scenes in this video" }).getByRole("listitem");
  await expect(parts.first()).toContainText("The waggle dance");
  await expect(parts.nth(1)).toContainText("Animated graphic");
  const saved = await (await page.request.get(`/api/v1/videos/${page.url().split("/").pop()}`)).json();
  expect(saved.style).toMatchObject({ theme: "vivid", music: "calm", effects_volume: 60 });
  expect(saved.scenes[1].graphic).toMatchObject({ kind: "steps", items: [{ text: "Sit still" }, { text: "Watch her turn", icon: "bee" }] });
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
  // The price is in view without opening the options.
  await expect(page.getByText("for at most $0.10 a step")).toBeVisible();
  await page.getByText("More options").click();
  await page.getByLabel("Limit for each step, USD").fill("0.05");
  await page.getByRole("button", { name: "Suggest topics about this" }).click();
  await page.getByRole("button", { name: "How bees vote on a new home" }).click();
  await expect(page.getByLabel("What is the video about?")).toHaveValue("How bees vote on a new home");
  expect(sent).toEqual({ model: "cloud:a", usd_cap: "0.05", subject: "bees" });
});

test("one button makes the whole video, and a refused file keeps the form", async ({ page }) => {
  test.setTimeout(180000);
  await page.request.put("/api/v1/video-tools", { data: { engine_url: "http://127.0.0.1:1", quality: "standard", stock: false } });
  // Other tests leave connections behind, and no real model may be called here.
  await page.route("**/api/v1/models", route => route.fulfill({ json: { models: [] } }));
  // The voice is a large download, so this run uses a language that has none.
  await page.goto("/videos");
  await page.getByLabel("What is the video about?").fill("Bees and maps");
  await page.getByLabel("Your script").fill("Bees dance to share a map.");
  await page.getByText("More options").click();
  await page.getByLabel("Language").fill("");
  await page.getByText("More options").click();
  await page.getByRole("button", { name: "Make my video" }).click();
  // A mistake in the closed options opens them.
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
  await expect(page.getByRole("heading", { name: "Your video", exact: true })).toBeVisible({ timeout: 120000 });
  await page.getByRole("button", { name: "3 Scenes" }).or(page.getByRole("button", { name: "Scenes", exact: true })).first().click();
  await expect(page.getByRole("listitem", { name: "Scene 1" }).getByLabel("Spoken words")).toHaveValue("Bees dance to share a map.");
  // The same run can be started from the files step of a project.
  await page.getByRole("button", { name: "Your files" }).click();
  await page.getByRole("button", { name: "Make the whole video" }).click();
  await expect(page.getByRole("heading", { name: "Your video", exact: true })).toBeVisible({ timeout: 120000 });
});

test("a brand kit is saved from one video and used in the next", async ({ page }) => {
  await page.goto("/videos");
  await page.getByLabel("What is the video about?").fill("Our spring sale");
  await page.locator("input[type=file]").setInputFiles([{ name: "logo.png", mimeType: "image/png", buffer: await picture(page) }]);
  await page.getByLabel(/Save my face, logo and music/).check();
  await page.getByRole("button", { name: "Go step by step" }).click();
  await expect(page).toHaveURL(/\/videos\/vid-/);
  await page.goto("/videos/brand");
  await expect(page.getByRole("list", { name: "Your files" })).toContainText("logo.png");
  await page.getByLabel("Color for highlights").fill("#336699");
  await page.getByLabel("Between scenes").selectOption("slide");
  await page.getByRole("link", { name: "← All videos" }).click();
  await expect(page.getByLabel("Use my brand kit")).toBeChecked();
  await page.getByLabel("What is the video about?").fill("Our summer sale");
  await page.getByRole("button", { name: "Go step by step" }).click();
  await expect(page).toHaveURL(/\/videos\/vid-/);
  const id = page.url().split("/").pop();
  const video = await (await page.request.get(`/api/v1/videos/${id}`)).json();
  expect(video.assets.map((a: { name: string }) => a.name)).toEqual(["logo.png"]);
  expect(video.style).toMatchObject({ accent: "#336699", transition: "slide" });
});

test("AI clips are set up with one button that shows what fits", async ({ page }) => {
  let sent: unknown; let job: unknown = null;
  await page.route("**/api/v1/video-tools", async route => {
    const real = await (await route.fetch()).json();
    await route.fulfill({ json: { ...real, setup: { computer: { kind: "nvidia", name: "NVIDIA GeForce RTX 3060", graphics_gb: 12, memory_gb: 32 },
      possible: true, installs_engine: true, disk_free_gb: 90, recommended: "standard", speech: { fits: false, download_gb: 17 }, job,
      choices: [{ id: "pictures", fits: true, ready: false, download_gb: 16 }, { id: "standard", fits: true, ready: false, download_gb: 34.1 },
        { id: "high", fits: false, ready: false, download_gb: 85 }] } } });
  });
  await page.route("**/api/v1/video-tools/setup", route => { sent = route.request().postDataJSON();
    job = { status: "running", percent: 12, message: "Downloading model file 1 of 6, 4.1 of 34.1 GB" };
    return route.fulfill({ status: 202, json: { started: true } }); });
  await page.goto("/videos");
  await page.getByText("AI clips, optional: not set up").click();
  await expect(page.getByText("NVIDIA GeForce RTX 3060 with 12 GB")).toBeVisible();
  await expect(page.getByRole("radio", { name: /Video clips.*Recommended/ })).toBeChecked();
  await page.getByRole("radio", { name: /Best video clips.*May not fit/ }).check();
  await page.getByRole("radio", { name: /Moving pictures/ }).check();
  await page.getByRole("button", { name: "Set up AI clips" }).click();
  await expect(page.getByText("Downloading model file 1 of 6")).toBeVisible();
  await expect(page.getByRole("progressbar", { name: "Setup progress" })).toHaveAttribute("value", "12");
  expect(sent).toEqual({ choice: "pictures", speech: false });
});

test("free photos can be switched off, and a Pexels key is kept out of the page", async ({ page }) => {
  await page.request.put("/api/v1/video-tools", { data: { engine_url: "http://127.0.0.1:1", stock: false } });
  await page.goto("/videos");
  await page.getByText("More options").click();
  const photos = page.getByLabel("Use free photos and films from the internet");
  await expect(photos).not.toBeChecked();
  await photos.check();
  await expect(page.getByText("Only a few search words from your script are sent.")).toBeVisible();
  await page.getByText("Add films from Pexels").click();
  await page.getByLabel("Pexels key").fill("not a key, but long enough");
  await page.getByRole("button", { name: "Save key" }).click();
  await expect(page.getByRole("alert").filter({ hasText: "Pexels" })).toContainText("does not look like");
  await page.getByLabel("Pexels key").fill("A1b2".repeat(10));
  await page.getByRole("button", { name: "Save key" }).click();
  await expect(page.getByText("Pexels films are on")).toBeVisible();
  expect(await page.content()).not.toContain("A1b2A1b2");
  await page.getByRole("button", { name: "Remove my Pexels key" }).click();
  await photos.uncheck();
  await expect(page.getByText("Add films from Pexels")).toHaveCount(0);
});
