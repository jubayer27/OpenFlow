"""Create a claim-limited, evidence-linked v0.72 manuscript source and receipts."""
import json
import shutil
from pathlib import Path

from computeflow.research.data import file_hash

ROOT = Path(__file__).resolve().parents[1]
OUT = Path('/Users/jubayer/Documents/Codex/2026-10-13/he/outputs') / 'ComputeFlow-v0.72'
OUT.mkdir(parents=True, exist_ok=True)
source = (ROOT / 'docs/paper/COMPUTEFLOW_PAPER_v0.71.md').read_text()


def replace_once(old, new):
    global source
    if source.count(old) != 1:
        raise ValueError(f'Expected one occurrence of {old[:80]!r}; found {source.count(old)}')
    source = source.replace(old, new)


replace_once('**Revision v0.71 — implementation and evidence refresh.** Updated <mention-date start="2026-10-13"/>. Target: a Q2 journal, with indexing system, category, year, venue and authors still to be specified. Selected literature refresh adds four primary sources; the earlier 37 references retain their 2026-10-07 verification history. Literature comparisons are attributed to published sources. ComputeFlow main-study results remain **RESULTS REQUIRED**. The local source and synthetic artifacts were inspected; no paid model calls or held-out real-model studies were run for this revision.',
'''**Revision v0.72 — development evidence refresh (not submission-ready).** Updated 2026-10-13. Venue-neutral manuscript; the target is a Q2 journal, but the indexing system, category, journal and author contact details are unselected. This revision adds the verified ICML 2026 adaptive-compute comparison, corrects the RADAR author metadata, records live free-endpoint development pilot evidence, and reports a failed larger collection as a protocol interruption. The 10-task study and two-task regression are descriptive pilots, not confirmatory comparisons. No paid OpenAI calls were made. The main held-out evaluation, independent scorer and dataset review, published-baseline reproductions, power decision and submission template remain incomplete.''')

replace_once('Its current research controller uses conditional empirical quality estimates and a one-step quality–cost objective; it does not solve a globally optimal planning problem.',
'''Its current research controller uses conditional empirical quality estimates and a one-step objective that can subtract estimated reserved USD and reserved tokens; it does not solve a globally optimal planning problem.''')

replace_once('These checks establish engineering behavior, not an empirical advantage over published methods. **RESULTS REQUIRED:** after an authorized pilot, study freeze, and held-out evaluation, report the workload, independent task count, quality difference and interval, cost difference and interval, controller overhead, and the resulting supported, unsupported, or inconclusive primary claims.',
'''A completed ten-task provider pilot and a two-task NVIDIA model-pool regression now provide descriptive task-success, token and latency observations. They are too small and were not preceded by a confirmatory freeze. A later 100-task response-panel attempt stopped after repeated provider response/transport errors and several unsettled admissions; it contributes no quality result. The manuscript therefore reports pilot values separately and retains **MAIN RESULTS REQUIRED**: a powered, independently reviewed, frozen held-out comparison with paired quality/resource effects and uncertainty.''')

replace_once('<tr><td>ComputeFlow</td><td>RESULTS REQUIRED.</td><td>No real-model performance comparison has been completed. Synthetic fixtures establish no relative advantage.</td></tr>',
'''<tr><td>ComputeFlow</td><td>Ten-question free-provider pilot, reported separately.</td><td>Exploratory cells only; no matched router baseline, powered claim, or published-method comparison.</td></tr>''')

replace_once('These sources are selectively checked additions, not an exhaustive literature survey. SeqRoute and Drift-Aware Sparse Routing are preprints; no reproduction or code-to-paper alignment is claimed. Our defensible current contribution is an inspectable implementation and evaluation instrument. Empirical value and any narrower algorithmic contribution remain open.',
'''RADAR is now an ICLR 2026 conference paper [38]. A distinct ICML 2026 method, “What If We Allocate Test-Time Compute Adaptively?”, uses iterative planning, tool/strategy selection and process-reward-model guidance to choose among reasoning trajectories. It directly overlaps adaptive test-time compute and verification; its trajectory search and verifier workload differ from our model/output-allowance API actions. We do not reproduce it or compare its reported MATH/AIME/AMO results with our GSM8K pilot [42]. The token-budget-aware pool-routing preprint focuses on fleet capacity and GPU cost rather than per-request API task success, so its serving results are contextual and not directly comparable [43].
These sources are selectively checked additions, not an exhaustive literature survey. SeqRoute, Drift-Aware Sparse Routing and the pool-routing source are preprints; no reproduction or code-to-paper alignment is claimed. Our defensible current contribution is an inspectable implementation and evaluation instrument. Empirical value and any narrower algorithmic contribution remain open.''')

replace_once('For continuation, the code compares the candidate\'s lower-bound-minus-reserved-cost objective against the current response\'s **upper** quality estimate; disabling uncertainty uses point estimates for both.',
'''For selection, the implemented score is $J(a)=q_L(a)-\\lambda_c\\widehat C_{\rm reserve}(a)-\\lambda_tR_{\rm reserve}(a)/1000$, where $q_L$ is the supported cell's Wilson lower bound (or the smoothed point estimate with uncertainty disabled), $\\widehat C_{\rm reserve}$ is the model-price estimate, and $R_{\rm reserve}$ is reserved input plus output tokens. The current comparison code uses $\\lambda_t=0.1$, $\\lambda_c=0$ in the NVIDIA development protocol. For continuation, it compares the candidate objective against the current response's **upper** quality estimate when uncertainty is enabled; disabling uncertainty uses point estimates for both.''')

replace_once(r'''$$
\widehat{J}(a\mid s)=\widehat{q}_{L}(a\mid s)-\lambda_{c}\widehat{c}_{\mathrm{reserved}}(a\mid s).
$$
Here the quality lower bound is empirical, and reserved cost is a local estimate.''',
r'''$$
\widehat{J}(a\mid s)=\widehat{q}_{L}(a\mid s)-\lambda_{c}\widehat{c}_{\mathrm{reserved}}(a\mid s)-\lambda_{t}\frac{R_{\mathrm{reserved}}(a\mid s)}{1000}.
$$
Here $R_{\mathrm{reserved}}=n_{\mathrm{input}}^{R}+n_{\mathrm{output}}^{R}$ is the locally reserved token envelope. For a live request the input reservation is $n_{\mathrm{input}}^{R}=3\lceil b_{\mathrm{UTF8}}/3\rceil+h$, with byte count $b_{\mathrm{UTF8}}$ and configured chat-template allowance $h$ (256 tokens in the NVIDIA study pool). The output reservation is the minimum of the action allowance and remaining model/context/request caps. This is a best-effort byte-envelope heuristic, not a provider tokenizer or certified universal upper bound. In the NVIDIA development protocol $\lambda_c=0$ because the advertised trial cash rate was locally set to zero, and $\lambda_t=0.1$; therefore that pilot cannot measure or establish dollar savings.''')

replace_once('On 2026-10-13, the inspected working tree passed **171 backend tests**, with one existing Starlette/httpx deprecation warning.',
'''On 2026-10-13, the inspected working tree passed **183 backend tests**, with one existing Starlette/httpx deprecation warning.''')

insert = '''
## C. Live Development Pilots and Collection Interruption
**TABLE IV. NVIDIA-hosted and free-provider development pilot (descriptive only).** Each row evaluates the same 10 distinct pilot questions at one output allowance; task outcomes across rows are paired. The GPT-OSS model was served by the Groq connection in this run. “Complete” is the controller terminal status; success is the independent numeric GSM8K-style exact match. Price estimates use the configured local snapshot and are not verified provider bills.
<table fit-page-width="true" header-row="true">
<tr><td>Hosted model / provider</td><td>Output cap</td><td>Correct / 10</td><td>Completed / 10</td><td>Mean total tokens</td><td>Median / P95 ms</td><td>Reservation violations</td><td>Recorded price estimate</td></tr>
<tr><td>GPT-OSS-20B / Groq</td><td>512</td><td>9</td><td>9</td><td>403.8</td><td>782 / 1,032</td><td>1</td><td>$0.000902</td></tr>
<tr><td>GPT-OSS-20B / Groq</td><td>2,048</td><td>9</td><td>9</td><td>544.2</td><td>718 / 1,980</td><td>1</td><td>$0.001323</td></tr>
<tr><td>Nemotron 3.5 Lightning / NVIDIA</td><td>512</td><td>0</td><td>0</td><td>602.6</td><td>5,327 / 11,315</td><td>1</td><td>$0.000000*</td></tr>
<tr><td>Nemotron 3.5 Lightning / NVIDIA</td><td>2,048</td><td>8</td><td>8</td><td>1,085.5</td><td>6,643 / 18,648</td><td>0</td><td>$0.000000*</td></tr>
<tr><td>Nemotron 3 Super / NVIDIA</td><td>512</td><td>9</td><td>9</td><td>367.5</td><td>2,824 / 5,654</td><td>0</td><td>$0.000000*</td></tr>
<tr><td>Nemotron 3 Super / NVIDIA</td><td>2,048</td><td>10</td><td>10</td><td>403.6</td><td>2,455 / 12,136</td><td>0</td><td>$0.000000*</td></tr>
</table>
*Zero is the locally entered free-trial cash price, not a verified invoice, unlimited quota, or zero compute cost. This small, single-repeat pilot has no multiplicity-adjusted inferential comparison. The 512-token Lightning arm returned no correct final answers, and its terminal diagnostics include nine unsupported-response stops plus one reservation violation. Longer allowance increased this model's task success in this pilot, but the table cannot establish a causal or general allowance effect. The GPT-OSS/Groq rows are not OpenAI API calls.

The post-fix NVIDIA-only regression evaluated two previously sampled pilot tasks across three NVIDIA-hosted model configurations and two allowances (12/12 settled rows, zero reported reservation violations, known usage on all rows). Exact-match counts were GPT-OSS 2/2 at both allowances, Nemotron 3 Super 2/2 at both, and Nemotron 3.5 Lightning 1/2 at 512 and 1/2 at 2,048. These six paired cells on two tasks are a smoke/regression check, not a model ranking.

The subsequent 100-task response-panel collection was interrupted after 83 settled rows returned `provider_response_or_transport_error`, six requests were cancelled with unknown usage, and three durable admissions had no settled result. All 89 returned rows had unknown usage. No successful-response panel, accuracy estimate, fit, policy selection or evaluation was produced. The nine cancelled/unsettled admissions remain preserved in the interrupted run record; no automatic resume is allowed. The interruption is evidence about the current adapter/service path and must be resolved before another panel attempt; these rows are excluded from the table above.
'''
replace_once('## C. Figures and Their Evidence Scope', insert + '\n## D. Figures and Their Evidence Scope')

replace_once('ComputeFlow provides a local implementation for studying observation-driven model/token allocation with action reservations, stored traces, and independent evaluation. Published work already establishes routing, cascades, joint compute allocation, and sequential adaptation. The proposed contribution must therefore be assessed through matched conditions and a carefully limited claim.\nOffline engineering checks reproduce saved analysis and exercise conservative claim logic. **RESULTS REQUIRED:** the final conclusion must state the actual held-out quality/cost effects and intervals, scope, overhead, and supported, unsupported, or inconclusive outcome after the licensed benchmark, authorized pilot, frozen protocol, and main studies are complete.',
'''ComputeFlow provides a local implementation for studying observation-driven model and token allocation with action reservations, stored traces and an independent evaluator. On a 10-question development pilot, outcomes varied by provider/model and output allowance, and reservation violations were observed. A separate two-question NVIDIA-only regression completed with known usage. These observations validate feasibility and reveal limitations; they do not establish routing superiority, matched-quality savings, calibration, causal benefit from escalation, or a Q2-level empirical contribution. The larger panel interruption leaves the controller's learned-policy comparison untested. A submission-ready empirical conclusion requires an independently reviewed scorer, a locked adequate evaluation, closest-method baselines, and reproducible figures and tables from the resulting complete run.''')

replace_once(' \\[38\\]',' \\[38\\]') if False else None
replace_once('N. S. Fernandez, B. Kveton, R. Rossi, A. Lan, and J. Wang,',
'''N. Fernandez, B. Kveton, R. A. Rossi, A. S. Lan, and Z. Wang,''')
replace_once('\\[41\\] C. H. Lee and P. Wong, “Drift-Aware LLM Routing with Sparse Contexts and Shared Budgets,” arXiv:2609.00662v1, September 2026. [Online]. Available: [Versioned paper](https://arxiv.org/abs/2609.00662v1).',
'''\\[41\\] C. H. Lee and P. Wong, “Drift-Aware LLM Routing with Sparse Contexts and Shared Budgets,” arXiv:2609.00662v1, September 2026. [Online]. Available: [Versioned paper](https://arxiv.org/abs/2609.00662v1).

\\[42\\] A. Bilal, M. A. Mohsin, M. Umer, A. Subhan, H. Rizwan, A. Mohsin, and D. F. Hougen, “What If We Allocate Test-Time Compute Adaptively?,” in *Proceedings of the 43rd International Conference on Machine Learning*, Proc. Mach. Learn. Res., vol. 306, 2026. [Online]. Available: [Official authors’ repository and paper citation](https://github.com/AhsanBilal7/adaptive-test-time-compute).

\\[43\\] H. Chen, X. Liu, J. Jiang, B. He, and X. Liu, “Token-Budget-Aware Pool Routing for Cost-Efficient LLM Inference,” arXiv:2604.09613v1, March 2026. [Online]. Available: [Versioned paper](https://arxiv.org/abs/2604.09613v1).''')

replace_once('The execution checklist is maintained in <mention-page url="https://app.notion.com/p/3f2d18353514815eb975ed3bc0ff194c"/>. This workspace note and the draft-status callout should be removed from the venue submission after all evidence gates are closed.',
'''The execution checklist is maintained in the linked Notion research record. This workspace note and the draft-status callout must remain for internal review and be removed only after all evidence gates are closed.''')

replace_once('Vector PDFs and rendered PNGs accompany this local revision. Figures 3–4 are engineering/workflow illustrations; replace Figure 3 with actual held-out operating points and task-clustered uncertainty before submission. Remaining result panels require real data: quality–latency, paired effects, calibration, allocation/replanning, ablations, and failure/unknown-usage accounting. Do not fabricate those panels.',
'''Figures 3–4 retain the earlier synthetic engineering comparison and claim-gate schematic. Figures 5–7 below show the actual development pilot and two-question regression. Figure 5 includes 95% Wilson intervals as descriptive precision only (n=10 per action); Figure 7 is a two-task smoke check with no ranking inference. None is a matched router baseline or a main-study result. A task-clustered policy comparison, calibration plots, and confirmatory ablations remain pending.''')

replace_once('**Figure 4. Paired claim rule.** A schematic shows quality non-inferiority, lower cost and evidence gates. It contains no real effect sizes. Unknown costs, incomplete grids and unauthenticated provenance prevent support.\n\n![Figure 4](figures/04-claim-gate.png)',
'''**Figure 4. Paired claim rule.** A schematic shows quality non-inferiority, lower cost and evidence gates. It contains no real effect sizes. Unknown costs, incomplete grids and unauthenticated provenance prevent support.

![Figure 4](figures/04-claim-gate.png)

**Figure 5. Development pilot exact-match success.** Points show the six provider/model and output-cap cells; bars are ordinary 95% Wilson intervals over the same ten paired tasks. The interval widths and small sample preclude a stable ranking.

![Figure 5](figures/05-live-pilot-1.png)

**Figure 6. Pilot success against mean recorded tokens.** Latency labels give the cell median. Model/provider configuration and output allowance co-vary; this is a descriptive operating-point plot, not causal evidence or a dollar frontier.

![Figure 6](figures/06-live-pilot-2.png)

**Figure 7. NVIDIA-only post-fix regression.** Correct answers per configuration over two pilot tasks. This checks post-fix execution and usage parsing only.

![Figure 7](figures/07-live-pilot-3.png)''')

path = OUT / 'COMPUTEFLOW_PAPER_v0.72.md'
path.write_text(source)
shutil.copy2(path, ROOT / 'docs/paper/COMPUTEFLOW_PAPER_v0.72.md')
print(json.dumps({'paper':str(path),'sha256':file_hash(path),'references':43,
  'main_study_status':'incomplete','exploratory_rows':72,
  'interrupted_panel_rows':89,'pdf':'not yet built'},indent=2))
