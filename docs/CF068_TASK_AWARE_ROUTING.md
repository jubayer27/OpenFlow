# CF-068 — Opt-in task-aware heuristic routing (v1)

Recorded 2026-11-06. Offline implementation only: no provider calls, spending, model/price selection, dependency change or frozen-study change.

## What the reviewed papers changed in our design

From `CF050_METHOD_REVIEW_2026-11-03.md` (design principles only; no code, weights, numbers or claimed results reused):

- **SCRouter v2** — route on task-conditioned need (model *and* output budget), not a single scalar. → v1 profiler emits a task family, complexity cues and a family-specific output-token estimate; capability requirements filter actions before cost ranking.
- **Signed Rescue Routing v1** — escalation is a signed gain and can harm; act conservatively under uncertainty. → v1 computes profile uncertainty (evidence strength and runner-up margin) and only bumps one tier when uncertain *and* near a threshold; chat is never bumped. Learned rescue/harm estimation stays in the separate paired-gain prototype.

## Implementation

- `computeflow/task_router.py`
  - `analyze()` / `profile_v1()` (`task-rules-v1`): 10 families (chat, general, coding, math, reasoning, extraction, summarization, translation, writing, image_generation), saturated weighted signals, complexity cues (multi-step, constraints, systems/scale code, formal, trivial), mixed-task term, uncertainty. `TaskAnalysis` contains only category names/numbers, never prompt text.
  - `CapabilityProfile` registry (`capability-registry-v1`): `supported/unsupported/unknown` capabilities and per-family fit with `source`. Mock profiles are labelled synthetic. Live models get descriptor-only facts; fit is `unknown` and therefore treated neutrally. No real-model capability is asserted.
  - `plan_task_aware()`: hard requirements reject (e.g. image generation for text-only models, abstaining with `missing_capability_*`), soft requirements reorder (structured output for extraction), then tier distance, under-provisioning penalty, family fit and cost. Every candidate still goes through the existing `plan()` feasibility/reservation logic. Non-balanced priorities filter by capability then use the existing ranking. `selection_basis` always ends in `_uncalibrated`.
- `routing_mode="task_aware"` and default policy `task-aware-v1`; controller/`/v1/plan` use the v1 profiler only for that policy and log a prompt-free `task_analysis` event. Defaults (`computeflow-v0`, `rules-v0`), the calibrated router and the model descriptors/snapshot digests are unchanged.
- `tests/test_task_router.py`: synthetic acceptance.

## Limits

Hand-written heuristic; no measured quality, cost or latency improvement is claimed. Keyword signals are English-centric and can be fooled. Making it the default requires CF-067 task-stratified evaluation against the existing policies under identical pools/caps. Live capability/fit entries need sourced, dated evidence before use.
