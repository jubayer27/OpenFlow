# Paper evidence workflow

The pipeline produces comparison tables and auditable calculations from saved observations. It is experiment preparation, not proof of research advantage. Real experiments and published-method reproduction remain necessary before the project reaches a “write the paper only” stage.

## Offline reproduction

Use the configured interpreter from the repository root and a new destination:

```sh
.venv/bin/python -m computeflow.research init-demo experiments/runs/my-demo
.venv/bin/python -m computeflow.research preview experiments/runs/my-demo/protocol.json --stage collect
.venv/bin/python -m computeflow.research collect experiments/runs/my-demo/protocol.json experiments/runs/my-demo/collection
.venv/bin/python -m computeflow.research fit experiments/runs/my-demo/collection experiments/runs/my-demo/quality.json
.venv/bin/python -m computeflow.research evaluate experiments/runs/my-demo/protocol.json experiments/runs/my-demo/evaluation --quality experiments/runs/my-demo/quality.json
.venv/bin/python -m computeflow.research analyze experiments/runs/my-demo/evaluation experiments/runs/my-demo/paper
```

Exports: PAPER_TABLES.md, table.csv, comparisons.csv, report.json and CLAIM_REPORT.md. Repeat analysis in another directory for identical saved-output calculations, without provider calls. Study checksums detect accidental modification; they do not prove independent authenticity. Source/configuration changes invalidate study resume. Synthetic demonstrations cannot support real-model claims.

## Fair comparisons and calculations

Systems receive identical held-out tasks and per-request budget arms through the same reservation runtime. Execution order is seeded and shuffled. Local baselines include always-small/medium/large, static routing, cascade, model-only and existing ComputeFlow. Ablations remove replanning, adaptive tokens, verification or uncertainty; always-verification is measured too. These are local policies, not reproduced RouteLLM, AutoMix or Cascade Routing implementations. Published-method comparisons need pinned sources, licenses, training/checkpoints, tuning budgets and explicit adaptation records.

Primary contrasts pair the full policy with the prespecified comparator within each budget. Repeats stay inside independent task clusters. Bootstrap primary intervals adjust across two metrics and budget arms; secondary/subgroup intervals are exploratory. Missing or duplicate task/system/repeat/budget observations block support. Report negative and inconclusive results alongside positive results.

Success counts failures and abstentions as zero. Coverage and conditional success are separate. Dollars equal micro-USD divided by 1,000,000; unknown cost remains unavailable. Cost savings percentage is descriptive, with no ratio CI. Exact formulas, paired effects and intervals are exported. Provider-reported costs and local price estimates must retain their labels; neither is audited billing. Latency is sequential wall time affected by the local host, network and provider load.

## Required real-evidence steps

1. Prepare licensed public tasks and separate private labels, with source revision and SHA-256 manifest. Freeze disjoint train/calibration/pilot/test splits. Exact normalized duplicates are rejected; semantic overlap and contamination require an independent audit. Current scoring supports strict JSON-object extraction and final numeric math answers only.
2. Configure providers through the local Providers page, then freeze concrete model IDs, prices, limits and dated official sources. Keep credentials outside study exports. Snapshot verification fields are operator assertions needing supporting evidence.
3. Obtain recorded owner spend authorization before paid calls. The JSON record requires version research-spend-authorization-v1, authorizer, approved_on, scope and max_cost_usd. Live protocols need execution_mode live, live snapshots, development_spend_authorized true, authorization_record path and best-effort budget arms. Shared admissions conservatively hold request caps across studies, including interrupted items; they do not reconcile invoices.
4. Collect train/calibration/pilot outcomes. Fit only train/calibration; exclude pilot from fitting. Check exact action feasibility, supported cells and calibration. Tune only development data.
5. Use pilot observations to justify sample size, practical non-inferiority margin, power target, exclusions and multiplicity. The free-text power_decision field is a record, not an automatic power calculation or statistical certification.
6. Finish closest-method reproduction/adaptation. Freeze protocol, policy, source and evidence before test execution; preserve a dated independent copy. frozen true is an operator declaration, not external preregistration.
7. Run live evaluation with --database-url for the configured store and --quality for the pinned artifact. Inspect interrupted admissions; do not blindly redispatch uncertain billable work. Analyze saved outputs and resolve violations, unknown costs and unsupported calibration before claims.

The implemented claim is lower recorded cost at non-inferior externally scored success against a named comparator on the frozen workload. Support requires quality CI lower bound at least minus the prespecified margin and cost CI upper bound below zero, plus all evidence gates. This cannot establish novelty, universal superiority, audited billing or user satisfaction. The controller is a one-step empirical policy, not an optimal planner; JSON verification checks format, not semantic correctness. Real pilot/main studies, strong published baselines and robustness/generalization studies remain open.
