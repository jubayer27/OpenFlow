# CF-056 — Rescue & Harm dashboard lab

Implemented 2026-11-03. Open `http://127.0.0.1:3000/paired-gain` or choose **Research → Rescue & Harm**. Select a scenario and click **Run synthetic replay**. Results can be downloaded with **Export replay JSON**. Changing any setting clears the old result; results are held in browser memory, not added to production request metrics.

Four fixed synthetic scenarios demonstrate rescue, harmful replacement, insufficient calibration support and unknown source usage. Call cap is 1–2, total token cap 0–512. Each simulated action reserves 74 tokens and consumes 50 when known. The first call counts; unknown usage retains reservations and leaves totals null. Low caps can prevent even the first action. The comparison includes keep-source, existing conditional-success selection, mean paired gain and conservative paired gain. All metrics come from the existing replay engine, not frontend calculations or invented model measurements. The same four replay arms share complete panels and budgets.

`POST /v1/research/paired-gain/demo` accepts only `scenario`, `max_model_calls` and `max_total_tokens`. Strict typed bounded inputs reject live mode, model overrides, uploaded paths and arbitrary labels. The endpoint uses the existing authentication, host/origin guards and dashboard proxy. It creates local synthetic observations in memory, fits aggregate cells and invokes reservation-backed replay. No vault/credential reads, network/provider calls, study files or private evaluation labels are needed. The API response contains aggregate cells/results and hashes, not row-level labels/task identities. No dependency/model/pricing versions changed.

The new page deliberately labels the policy as a **synthetic research prototype**. This enables interactive testing in the dashboard and does not activate it for real prompts in Live Router. No model-quality, savings, causality, novelty or publication-readiness claim. Real dataset mapping, independent protocol/method review, complete accounting, matched evaluation and a separately versioned live integration remain CF-050 gates.

Files: `computeflow/research/gain_demo.py`, `computeflow/api.py`, `apps/dashboard/components/paired-gain.tsx`, navigation in `console.tsx`, `tests/test_gain_dashboard.py` and dashboard `tests/paired-gain.spec.ts`. Read the installed Next.js 16.3.8 client-component guide before implementation, per dashboard AGENTS; no framework upgrade selected.

Exact next task: CF-050 validate complete development-panel provenance, disjoint groups/splits and nullable usage/scoring mappings under `research-review/PAIRED_GAIN_DEVELOPMENT_v0.1.md`, then independently review the protocol before real replay or live activation. CF-054 native roles/context/history is separate product work.


## Verification

17 new API checks and 241 full offline backend tests pass (one existing TestClient warning). Dashboard typecheck/production build and Ruff/diff checks pass. Eight existing managed production browser checks and two new desktop/mobile checks pass; desktop/mobile screenshots inspected. Initial test-only locator ambiguities were corrected before the final two-test run. User-facing page and proxy replay return HTTP 200 with zero provider calls. The local API at 8000 and production dashboard at 3000 remain running; isolated test servers were stopped.
