# ComputeFlow Local Routing Brain & BARD-SR Algorithm (`CF-069` / `CF-070`)

## 1. Architecture Overview

The **ComputeFlow Local Routing Brain** ([`LocalRoutingBrainModel`](file:///Users/jubayer/Documents/Project/OpenFlow/computeflow/local_brain.py#L947-L1077)) is a small, zero-marginal-cost local model (`0.5B`–`1.7B` parameters, e.g., `Qwen/Qwen2.5-0.5B-Instruct`, `Qwen/Qwen2.5-1.5B-Instruct`, or `Qwen/Qwen3-0.6B`/`1.7B`) paired with our custom **BARD-SR** (**B**udget-**A**ware **R**isk-**D**ecomposed **S**ub-**T**ask **R**outing) algorithm.

Instead of treating a user prompt as a monolithic single-model routing decision, the Local Brain:
1. **Decomposes** complex prompts into a topological sub-task DAG $G = (V, E)$ of 1–4 nodes (`SubTaskSpec`), identifying each sub-task's domain (`family`), `difficulty`, downstream error-propagation `criticality`, and deterministic `verifier_kind` (`step_math`, `code_ast`, `json_schema`, or `general_constraints`).
2. **Routes Heterogeneously Across Free, Local, and Paid LLMs** ([`allocate_bard_sr`](file:///Users/jubayer/Documents/Project/OpenFlow/computeflow/local_brain.py#L300-L590)):
   - Routine sub-tasks (summarization, translation, boilerplate formatting, JSON extraction) are offloaded to **Free (`$0`)** or **Local (`$0`)** LLMs whenever their lower-bound accuracy satisfies the node's quality floor.
   - High-criticality foundation sub-tasks (hard math derivations, algorithm implementation, formal proofs) are either routed directly to a **Paid Specialist LLM** or paired with a **Pre-Reserved Surgical Recovery Buffer** (`recovery_buffer_tokens`, `recovery_buffer_micro_usd`).
3. **Guarantees Output Accuracy Inside Budget** via 4 mechanisms:
   - **Pre-Dispatch Wilson Lower-Bound Quality Gate**: Every node $v$ has a criticality-scaled accuracy floor $\tau_v$. Using empirical Wilson 95% confidence bounds from [`LocalBrainArtifact`](file:///Users/jubayer/Documents/Project/OpenFlow/computeflow/local_brain.py#L751-L763), BARD-SR rejects any model/token-cap assignment whose effective lower bound $\hat{q}_{\mathrm{lower}}(v, m, b) < \tau_v$, abstaining cleanly (`insufficient_budget_for_quality_floor`) before wasting tokens if the budget cannot support the accuracy floor.
   - **Pre-Reserved Surgical Recovery Buffer**: Whenever a `$0` Free/Local model is assigned to a non-trivial node, BARD-SR checks that the remaining `ComputeBudget` can hold a fallback reservation on a stronger paid/large model.
   - **Node-Level Step & AST Verification + Surgical Repair** ([`verify_and_plan_surgical_repair`](file:///Users/jubayer/Documents/Project/OpenFlow/computeflow/local_brain.py#L593-L710)): Each node's output is audited by the 5-state discriminative verifier (`step_verified`, `unverified_bare`, `reasoning_starved`, `truncated_unverified`, `format_invalid`) plus `ast.parse` syntax verification for Python code (`verify_code_ast`). If a single sub-task fails verification, only that failed node is re-dispatched with its verified prefix steps preserved.
   - **Harm-Free Selective Synthesis ($\Phi_{\mathrm{synth}}$)** ([`resolve_node_output_harm_free`](file:///Users/jubayer/Documents/Project/OpenFlow/computeflow/local_brain.py#L713-L723)): Guarantees $0\%$ escalation harm by never allowing an unverified fallback response to overwrite a `step_verified` primary output.

---

## 2. Open-Source Datasets for 50K+ Training (No Synthetic Data Generation)

The importer in [`computeflow/research/brain_dataset.py`](file:///Users/jubayer/Documents/Project/OpenFlow/computeflow/research/brain_dataset.py) loads real open-source datasets directly from HuggingFace Hub or local files (`.json`, `.jsonl`, `.parquet`, `.csv`) and converts them into Stage 1 SFT (`sft_train.jsonl`), Stage 2 Signed-Gain DPO (`dpo_pairs.jsonl`), and the empirical [`LocalBrainArtifact`](file:///Users/jubayer/Documents/Project/OpenFlow/computeflow/local_brain.py#L751-L763) (`brain_artifact.json`):

| Open-Source Dataset | Origin / ID | License | Size | Training Role |
| :--- | :--- | :--- | :--- | :--- |
| **RouterBench** | `withmartian/routerbench` | Apache-2.0 | 36,497 prompts $\times$ 11 LLMs (~401K evals) | Empirical multi-LLM cost & accuracy outcomes across GSM8K, MMLU, MBPP, MT-Bench |
| **LLMRouterBench** | `NPULH/LLMRouterBench` | Apache-2.0 | 400,000+ instances across 33 LLMs | Free/open-weights vs. paid proprietary model routing supervision |
| **Microsoft TaskBench** | `microsoft/TaskBench` | MIT | 28,000+ multi-step task DAGs | Ground-truth multi-node sub-task DAG decomposition supervision |
| **GSM8K Public Split** | `openai/grade-school-math` (`experiments/datasets/gsm8k-v2/prepared/public.json`) | MIT | 6,717 train/cal prompts (`test` split excluded) | Step-structured math reasoning supervision |

---

## 3. How to Import Open-Source Datasets & Train Your Model

### Step 1: Import from HuggingFace Hub or Local Open-Source Files
```bash
# Example A: Import from HuggingFace Hub (e.g., RouterBench + TaskBench)
.venv/bin/python -m computeflow.research.brain_dataset \
  --hf-dataset withmartian/routerbench \
  --hf-dataset microsoft/TaskBench \
  --max-rows 30000 \
  --output-dir experiments/datasets/imported-brain-data

# Example B: Import from local JSON / JSONL / Parquet / CSV files
.venv/bin/python -m computeflow.research.brain_dataset \
  --input-file experiments/datasets/gsm8k-v2/prepared/public.json \
  --input-file experiments/runs/nvidia-development-v6/development/0/collection/observations.json \
  --output-dir experiments/datasets/imported-brain-data
```

### Step 2: Run Stage 1 LoRA SFT + Stage 2 Signed-Gain DPO Training
```bash
.venv/bin/python scripts/train_local_brain.py \
  --hf-dataset withmartian/routerbench \
  --hf-dataset microsoft/TaskBench \
  --base-model Qwen/Qwen2.5-0.5B-Instruct \
  --output-model-dir experiments/models/local-brain \
  --run-lora-training \
  --epochs 1
```

### Step 3: Load the Trained Model in ComputeFlow Runtime
```python
from computeflow.local_brain import LocalRoutingBrainModel

# Load calibrated brain artifact + trained HuggingFace LoRA adapter (or Ollama local server)
brain = LocalRoutingBrainModel.from_pretrained(
    "experiments/models/local-brain",
    base_model="Qwen/Qwen2.5-0.5B-Instruct",
    quality_floor=0.60,
)
```
