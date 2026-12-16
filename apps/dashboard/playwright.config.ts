import { defineConfig } from "@playwright/test";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { resolve } from "node:path";

const managed = process.env.COMPUTEFLOW_E2E_MANAGED === "1";
const baseURL = managed ? "http://127.0.0.1:13000" : "http://127.0.0.1:3000";
const testDirectory = managed ? mkdtempSync(resolve(tmpdir(), "computeflow-e2e-")) : "";
const root = resolve(__dirname, "../..");

export default defineConfig({
  testDir: "./tests",
  workers: 1,
  timeout: 45000,
  // Setup opens on a first visit; setup.spec.ts clears this to test it.
  use: { baseURL, storageState: { cookies: [], origins: [{ origin: baseURL, localStorage: [{ name: "openflow-setup", value: "done" }] }] }, viewport: { width: 1440, height: 1000 },
    screenshot: "only-on-failure", trace: "retain-on-failure" },
  webServer: managed ? [
    {
      command: `${process.env.COMPUTEFLOW_PYTHON || ".venv/bin/python"} -m uvicorn computeflow.api:app --host 127.0.0.1 --port 18000`,
      cwd: root, url: "http://127.0.0.1:18000/health/ready", reuseExistingServer: false,
      env: { COMPUTEFLOW_DATABASE_URL: `sqlite:///${testDirectory}/test.db`,
        COMPUTEFLOW_VAULT_PATH: `${testDirectory}/provider.key`,
        COMPUTEFLOW_API_KEY: "", COMPUTEFLOW_ALLOWED_HOSTS: "127.0.0.1,localhost",
        COMPUTEFLOW_ALLOWED_ORIGINS: baseURL },
    },
    {
      command: "npm exec --workspace=apps/dashboard -- next start --hostname 127.0.0.1 --port 13000",
      cwd: root, url: baseURL, reuseExistingServer: false,
      env: { COMPUTEFLOW_API_URL: "http://127.0.0.1:18000", COMPUTEFLOW_API_KEY: "",
        COMPUTEFLOW_DASHBOARD_HOSTS: "127.0.0.1,localhost" },
    },
  ] : undefined,
});
