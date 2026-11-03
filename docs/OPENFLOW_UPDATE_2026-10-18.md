# OpenFlow update — 18 October 2026

## Current direction

Build the routing service now; train and validate a dataset-based router later. OpenFlow selects among connected, enabled LLMs using cost, speed, balanced routing, or a user-assigned quality tier, subject to request budgets. It is an orchestration system, not a newly trained foundation LLM. Quality-tier routing is not evidence of measured answer quality.

## Implemented in this update (CF-045 / CF-015)

- Optional `Idempotency-Key` on buffered chat. A unique database claim is saved before dispatch; the key and normalized request are stored as hashes. Identical retries return the original saved answer and usage. Changed payloads return HTTP 409. Concurrent/incomplete requests return 409 with the original request ID where available, without redispatch. A saved terminal result can reconstruct the response after a crash before response caching.
- Unknown-usage failures remain unknown on replay. An orphan claim from a crash before request linking stays blocked; inspect the original state rather than automatically issue a new key. This favors preventing duplicate provider spend over automatically recovering every request. Queue rejection after claiming likewise retains the key. Keys are scoped to this single-user local installation and have no automatic expiry.
- Chat responses expose routing priority, selection basis, elapsed time, trace URL, and an explicit general-chat validation limitation.
- The requested `max_tokens` now reaches the initial planner. Live input reservations account for the existing provider-specific input envelope instead of using only the smaller profiling estimate. Dollar admission still uses configured price estimates, not verified invoices.
- Added migration 0003; original request/config/ledger and prior experiment evidence remain intact.

## Research evidence checked from disk

The earlier state files incorrectly described collection as active. The retained 15 October collection verification records 320 completed fitting/calibration actions, a passed exact grid audit, known usage, and no reservation violations. A fitted `quality.json` exists (52 action cells; 32 marked supported). These counts are internal artifact checks, not a general-chat performance result.

The subsequent fresh policy comparison is **halted at 25 of 200 planned task/policy rows**: 22 completed, two abstained, one provider failure; one row has unknown usage and no row records a reservation violation. Do not extrapolate accuracy, savings, paired variance, or power from this incomplete collection. The previous protocol remains a candidate, not an executable freeze. Official test results, independent review, and journal readiness remain incomplete. Historical source snapshots must not be replaced with today's changed application code.

No model inference, additional dataset collection, training, paid calls, publication, or deployment was performed in this update.

## Next stages

1. **CF-054: conversation interface and context contract.** Implement persistent conversations, bounded context, delete/cancel, and a buffered chat view using the idempotent endpoint. The current API serializes role-labelled messages as text for the provider; native role preservation and conversation storage are still required. It is not yet a complete everyday chat product.
2. **CF-050: dataset design and learned router.** Build independently scored examples across the intended general-chat, reasoning, coding and extraction domains. Preserve disjoint grouped train/calibration/development/test splits; keep test labels outside routing. Fit a routing predictor (not the provider foundation models), calibrate confidence, and fall back to the deterministic policy outside validated coverage.
3. **Research completion.** Diagnose the interrupted development comparison, account for unknown usage, and prepare a new versioned execution/source receipt before any further collection. Complete matched baseline evaluation, power decisions, independent review, and exact freeze before official-test dispatch. Keep engineering acceptance separate from scientific claims.

## Dataset contract for the later phase

Each approved example should record task ID/group, consent/license provenance, domain/language, prompt/context reference or approved redacted text, split, provider/model/settings revision, policy and price snapshot, selected action and output allowance, independently scored quality and evaluator version, provider input/output usage with an explicit unknown state, measured latency, failure status, and request/trace identity. Collect comparable candidate-model outcomes where feasible; a single selected-model outcome cannot label every alternative. Preserve uncertainty and failed requests instead of silently dropping them.

Optimize measured quality subject to cost and latency constraints. Compare against always-cheap, always-strong, static heuristic, and cascade policies using the same eligible model pool and accounting. Report accuracy/quality, cost or token resource use, latency, failures and uncertainty by domain; separate free endpoint token efficiency from verified cash savings. Freeze the training revision before inspecting held-out results.

## Verification for this update

- Full offline backend suite: **197 passed** (40.15 seconds).
- Focused chat/provider/service/migration checks: **43 passed**.
- Targeted Ruff and `git diff --check`: passed.
- One pre-existing Starlette/httpx deprecation warning remains. No dependency upgrade was made.
- Simulated provider tests exercise actual routing/reservation/adapter paths; they are not a new hosted-provider performance or billing test.
