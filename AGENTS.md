# ComputeFlow repository instructions

Read `COMPUTEFLOW_DEVELOPMENT_SPEC.md`, `docs/DEVELOPMENT_STATE.md`, `docs/TASKS.md`, and the latest `docs/SESSION_LOG.md` entry before development. Inspect code and Git status before trusting task labels.

Build budget-constrained inference orchestration with separate online estimates and external evaluation. Do not invent research results, prices, model capabilities, or implementation status. Every dispatched model action must have a reservation; unknown provider usage remains unknown. Keep credentials and hidden final-evaluation labels out of prompts, traces, and the dashboard.

Use task IDs, make coherent changes, run relevant offline checks, and update the task, state, and session files with actual evidence and an exact next task. Paid calls need a recorded spend cap. Do not overwrite unrelated changes.

## Owner preference: current sources and versions

Always verify the latest available authoritative sources, resources, datasets, documentation, models, prices and stable software versions when selecting or refreshing them. Record the verification date, official origin, exact release/revision and applicable license; do not assume a previously remembered version is current. Check compatibility before upgrading dependencies and preserve existing work.

For reproducibility, pin the selected versions, revisions, dependency locks and artifact hashes. After a study is frozen, retain its exact inputs; introduce newer versions through a documented new revision and review rather than silently changing the frozen study. Latest official releases may be archived or old: disclose this and distinguish publication date from verification date. Experimental/beta versions require an explicit rationale rather than automatically replacing a stable version. This preference does not authorize paid calls, spending, deployment or other previously restricted actions.
