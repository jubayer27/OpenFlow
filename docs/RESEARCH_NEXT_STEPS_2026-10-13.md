# First live development pilot — 2026-10-13

**Exploratory pilot only. No held-out main-study results or model ranking.**

Ten disjoint pilot tasks were each run on three configured models at 512 and 2048 output tokens: 60 one-attempt observations. Final labels were used only after execution. The official reserved test split was untouched.

| Model | Allowance | Successful requests / 10 | Completed / 10 | Missing final answers | Median ms | Mean charged tokens |
|---|---:|---:|---:|---:|---:|---:|
| nvidia/nemotron-3.5-lightning-30b-a3b | 512 | 0 | 0 | 10 | 5327.3 | 602.6 |
| nvidia/nemotron-3.5-lightning-30b-a3b | 2048 | 8 | 8 | 2 | 6643.0 | 1085.5 |
| nvidia/nemotron-3-super-120b-a12b | 512 | 9 | 9 | 1 | 2824.4 | 367.5 |
| nvidia/nemotron-3-super-120b-a12b | 2048 | 10 | 10 | 0 | 2454.8 | 403.6 |
| openai/gpt-oss-20b | 512 | 9 | 9 | 1 | 781.8 | 403.8 |
| openai/gpt-oss-20b | 2048 | 9 | 9 | 1 | 717.7 | 544.2 |

Token totals count input plus output; reasoning is an output subset and is not counted twice. Failures and abstentions score zero, even if a discarded answer happens to match. Success describes the full request, not standalone model capability. P95, overhead, usage, terminal reasons, violations and cost bases are in the JSON/CSV.

Shared authorization admissions total USD 0.150; USD 1.850 remains uncommitted. Pilot recorded price estimate: USD 0.002225; smoke estimate: USD 0.000024. These are operator-price calculations, not audited bills. NVIDIA zero rates denote the advertised trial cash price; Groq rates are list/reference estimates, so no cash-savings claim is made.

Sealed bundle checksums, complete grid, fresh source archive and independent CSV arithmetic checks pass. The old synthetic source discrepancy is not repaired by this receipt.

## Next research work

1. Correct reasoning-only/truncated response classification and test usage preservation. Keep this pilot immutable; use a new source/protocol revision for later runs.
2. Confirm free-tier/credit conditions and configure a paid OpenAI candidate if retaining dollar-cost comparisons. Define cash, reference-cost, token and latency estimands separately.
3. Collect separate training and calibration tasks across feasible model/token cells; evaluate calibration support before enabling the empirical controller.
4. Integrate a strong learned-routing baseline and a post-answer/resource-aware baseline with matched models, prompts, accounting and development-only tuning.
5. Use pilot evidence to justify a practical quality margin and independent task count, then freeze the study before running the reserved test set.
6. Run main, ablation and robustness comparisons; generate real result figures and update publication claims to actual outcomes.

Q2 submission additionally requires a selected journal/ranking category/year, correspondence and coauthor details, factual disclosures and the official venue template.
