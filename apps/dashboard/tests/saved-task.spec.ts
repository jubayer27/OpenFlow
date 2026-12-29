import { expect, test } from "@playwright/test";

test("the simple Task page reopens a saved thread and continues it", async ({ page }) => {
  // Other tests leave cloud models in the shared data, and the first route depends on the models.
  await page.route("**/api/v1/models", route => route.fulfill({ json: { models: [{ id: "loc:a", provider: "loc", enabled: true,
    synthetic: false, local: true, input_micro_usd_per_1k: 0, output_micro_usd_per_1k: 0 }] } }));
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/playground");
  await expect(page.getByRole("heading", { name: "What do you want to get done?" })).toBeVisible();
  await page.getByLabel("Model routing").selectOption("demo");
  await page.getByLabel("Your task").fill("Summarize my workday plan.");
  await page.getByRole("button", { name: "Run task", exact: true }).click();
  await expect(page.getByText("Demo completed without a live model call.")).toBeVisible();
  const saved = page.getByRole("combobox", { name: "Saved tasks", exact: true });
  await expect(saved.locator("option")).toContainText(["Choose a task", "Summarize my workday plan."]);
  const id = await saved.inputValue();
  await page.reload();
  await saved.selectOption(id);
  await expect(page.getByRole("region", { name: "Task conversation" })
    .getByText("Summarize my workday plan.", { exact: true })).toBeVisible();
  await page.getByLabel("Model routing").selectOption("demo");
  await page.getByLabel("Your task").fill("Make it shorter.");
  await page.getByRole("button", { name: "Run task", exact: true }).click();
  await expect(page.getByText("Demo completed without a live model call.")).toHaveCount(2);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await page.goto("/");
  await page.getByRole("region", { name: "Saved tasks" }).getByRole("link", { name: "Summarize my workday plan." }).first().click();
  await expect(page.getByLabel("Model routing")).toHaveValue("local");
  await expect(page.getByText("Demo completed without a live model call.")).toHaveCount(2);
});

test("paid task files require an explicit cap and a fresh cloud permission", async ({ page }) => {
  await page.route("**/api/v1/companion/files?dir=*", route => route.fulfill({
    json: { workspace_name: "Project", dir: ".", parent: null, entries: [
      { name: "notes.txt", kind: "file", path: "notes.txt" },
      { name: "example.txt", kind: "file", path: "example.txt" },
    ] },
  }));
  await page.goto("/playground");
  await page.getByLabel("Your task").fill("Summarize the selected file.");
  await page.getByRole("button", { name: "Workspace files" }).click();
  await page.getByRole("button", { name: "notes.txt" }).click();
  await page.getByLabel("Model routing").selectOption("cloud_and_local");
  const run = page.getByRole("button", { name: "Run task", exact: true });
  const consent = page.getByRole("checkbox", { name: "Allow selected file content to be sent to a cloud model for this run" });
  await expect(run).toBeDisabled();
  await page.getByLabel("USD cap").fill("0.01");
  await expect(run).toBeDisabled();
  await consent.check();
  await expect(run).toBeEnabled();
  await page.getByRole("button", { name: "example.txt" }).click();
  await expect(consent).not.toBeChecked();
  await expect(run).toBeDisabled();
  await page.getByLabel("Model routing").selectOption("plan_local");
  await expect(run).toBeEnabled();
  await expect(consent).toHaveCount(0);
});

test("the workspace file picker separates proposing an edit from applying it", async ({ page }) => {
  const id = "task-browser-fixture";
  const committed = { id, revision: 1, turns: [] as object[] };
  await page.route("**/api/v1/conversations?kind=task", route => route.request().method() === "POST"
    ? route.fulfill({ json: { id, revision: 0, turns: [] } })
    : route.fulfill({ json: { conversations: [{ id, title: "Fix the calculation", turn_count: 1 }] } }));
  await page.route("**/api/v1/companion/files?dir=*", route => route.fulfill({
    json: { workspace_name: "Project", dir: ".", parent: null, entries: [{ name: "calc.py", kind: "file", path: "src/calc.py" }] },
  }));
  let applied = false;
  await page.route(`**/api/v1/tasks/${id}/run`, async route => {
    const request = route.request().postDataJSON();
    expect(request).toMatchObject({ route: "local", paths: ["src/calc.py"], edit_target: "src/calc.py" });
    committed.turns.push({
      id: request.turn_id, content: request.content, task: { phase: "work", paths: request.paths, edit: { path: request.edit_target } },
      result: { status: "completed", answer: "diff", budget: { model_calls: 1, usage_status: "known" }, cost_micro_usd: 0 },
    });
    await route.fulfill({ json: committed });
  });
  await page.route(`**/api/v1/conversations/${id}`, route => route.fulfill({ json: committed }));
  await page.route(`**/api/v1/tasks/${id}/turns/*/edit`, async route => {
    if (route.request().method() === "GET") {
      await route.fulfill({ json: { path: "src/calc.py", diff: "-return 7\n+return 8", approval: "a".repeat(64) } });
    } else {
      expect(route.request().postDataJSON().approval).toBe("a".repeat(64));
      applied = true;
      (committed.turns[0] as { task: { applied_at?: string } }).task.applied_at = "saved";
      await route.fulfill({ json: { applied: true, path: "src/calc.py" } });
    }
  });
  await page.goto("/playground");
  await page.getByLabel("Model routing").selectOption("local");
  await page.getByRole("button", { name: "Workspace files" }).click();
  await page.getByRole("button", { name: "calc.py" }).click();
  await page.getByLabel("File to edit").selectOption("src/calc.py");
  await page.getByLabel("Your task").fill("Fix the calculation.");
  await page.getByRole("button", { name: "Run task", exact: true }).click();
  await page.getByRole("button", { name: "Review edit to src/calc.py" }).click();
  await expect(page.getByLabel("Proposed file changes")).toContainText("+return 8");
  expect(applied).toBe(false);
  await page.getByRole("button", { name: "Apply this edit" }).click();
  await expect(page.getByText("Changes applied to src/calc.py.", { exact: true })).toBeVisible();
  expect(applied).toBe(true);
});

test("multi-file task patch reviews per-file diffs and applies atomically", async ({ page }) => {
  const id = "task-multifile-fixture";
  const committed = { id, revision: 1, turns: [] as object[] };
  await page.route("**/api/v1/conversations?kind=task", route => route.request().method() === "POST"
    ? route.fulfill({ json: { id, revision: 0, turns: [] } })
    : route.fulfill({ json: { conversations: [{ id, title: "Update calc and helper", turn_count: 1 }] } }));
  await page.route("**/api/v1/companion/files?dir=*", route => route.fulfill({
    json: { workspace_name: "Project", dir: ".", parent: null, entries: [
      { name: "calc.py", kind: "file", path: "src/calc.py" },
      { name: "helper.py", kind: "file", path: "src/helper.py" },
    ] },
  }));
  let applied = false;
  await page.route(`**/api/v1/tasks/${id}/run`, async route => {
    const request = route.request().postDataJSON();
    expect(request).toMatchObject({
      route: "local",
      paths: ["src/calc.py", "src/helper.py"],
      edit_target: null,
      edit_targets: ["src/calc.py", "src/helper.py"],
    });
    committed.turns.push({
      id: request.turn_id,
      content: request.content,
      task: {
        phase: "work",
        paths: request.paths,
        edit: { path: "src/calc.py, src/helper.py", paths: ["src/calc.py", "src/helper.py"] },
      },
      result: { status: "completed", answer: "patch", budget: { model_calls: 1, usage_status: "known" }, cost_micro_usd: 0 },
    });
    await route.fulfill({ json: committed });
  });
  await page.route(`**/api/v1/conversations/${id}`, route => route.fulfill({ json: committed }));
  await page.route(`**/api/v1/tasks/${id}/turns/*/edit`, async route => {
    if (route.request().method() === "GET") {
      await route.fulfill({
        json: {
          path: "src/calc.py, src/helper.py",
          paths: ["src/calc.py", "src/helper.py"],
          files: [
            { path: "src/calc.py", diff: "-return x + STEP\n+return x * STEP" },
            { path: "src/helper.py", diff: "-STEP = 1\n+STEP = 2" },
          ],
          diff: "-return x + STEP\n+return x * STEP\n-STEP = 1\n+STEP = 2",
          approval: "b".repeat(64),
        },
      });
    } else {
      expect(route.request().postDataJSON().approval).toBe("b".repeat(64));
      applied = true;
      (committed.turns[0] as { task: { applied_at?: string; applied_path?: string } }).task.applied_at = "saved";
      (committed.turns[0] as { task: { applied_path?: string } }).task.applied_path = "src/calc.py, src/helper.py";
      await route.fulfill({ json: { applied: true, path: "src/calc.py, src/helper.py", paths: ["src/calc.py", "src/helper.py"] } });
    }
  });
  await page.goto("/playground");
  await page.getByLabel("Model routing").selectOption("local");
  await page.getByRole("button", { name: "Workspace files" }).click();
  await page.getByRole("button", { name: "calc.py" }).click();
  await page.getByRole("button", { name: "helper.py" }).click();
  await page.getByLabel("File to edit").selectOption("__all__");
  await page.getByLabel("Your task").fill("Update calc and helper.");
  await page.getByRole("button", { name: "Run task", exact: true }).click();
  await page.getByRole("button", { name: "Review edit to src/calc.py, src/helper.py" }).click();
  await expect(page.getByLabel("Proposed file changes")).toContainText("+return x * STEP");
  await expect(page.getByLabel("Proposed file changes")).toContainText("+STEP = 2");
  expect(applied).toBe(false);
  await page.getByRole("button", { name: "Apply this edit" }).click();
  await expect(page.getByText("Changes applied to src/calc.py, src/helper.py.", { exact: true })).toBeVisible();
  expect(applied).toBe(true);
});
