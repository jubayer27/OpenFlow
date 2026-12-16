"""Paper v1.1-aligned routing evidence registry and domain regime advisor.

Legacy `tier_router.py` (CF-088 TwinRouterBench) remains preserved and
`deployment_ready=False` because its middle-tier calibration deficit was never
patched post-hoc. This module provides the honest v1.1 replacement:
1. Exposes verified v1.1 empirical receipts (FINAL N=318 r4, Live Ollama DAG
   r1/r2, Hosted GSM8K N=80) with their SHA-256 artifact pins.
2. Maps each live request to its empirically grounded operating regime without
   inventing unvalidated general-chat quality scores.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict

from computeflow.contracts import ComputeBudget, TaskProfile

VALIDATED_TASK_FAMILIES = frozenset({"math", "coding", "extraction", "mc_reasoning"})

V11_EVIDENCE_MANIFEST: dict[str, Any] = {
    "paper_version": "v1.1",
    "legacy_tier_router_status": {
        "module": "computeflow/tier_router.py",
        "deployment_ready": False,
        "disposition": "preserved_offline_only_superseded_by_v1.1_pillars",
        "reason": "CF-088 middle-tier calibration deficit on TwinRouterBench; never enabled live.",
    },
    "verified_receipts": {
        "final_holdout_r4": {
            "path": "experiments/models/multidomain-final-confirmatory-r4/final_confirmatory_report.json",
            "sha256": "c47adefe8a586a428a3d52102482920c5c758d9103f1aa1b54f1c4b23c26e753",
            "preregistration_sha256": "5eb35868",
            "retuned_after_unseal": False,
            "n_panels": 318,
            "n_outputs": 6392,
            "hard_budget_gate_lift_pp": [65.41, 66.67],
            "vstep_separation_pp": 55.67,
            "edge_anchor_mlp_lift_pp": 21.38,
            "unconstrained_b1_note": "Single-call RouteLLM (87.42%) slightly edges 2-stage cascades (85.22-85.85%, Holm p=0.277 NS).",
        },
        "live_dag_mixed_r2": {
            "path": "experiments/models/live-dag-benchmark-r2/live_dag_mixed_report.json",
            "sha256": "7eb5b593",
            "n_workflows": 30,
            "failure_rate": 0.40,
            "token_savings_vs_restart_pct": 14.67,
            "latency_savings_vs_restart_pct": 7.43,
            "token_savings_vs_recr_d_pct": 8.75,
            "latency_savings_vs_recr_d_pct": 17.00,
            "ledger_violations": 0,
        },
        "live_dag_stress_r1": {
            "path": "experiments/models/live-dag-benchmark-r1/live_dag_report.json",
            "sha256": "ebe96eb8",
            "n_workflows": 30,
            "accuracy_before_pct": 0.0,
            "accuracy_after_pct": 100.0,
            "token_savings_vs_restart_pct": 34.66,
            "ledger_violations": 0,
        },
        "hosted_gsm8k_panel": {
            "n_tasks": 80,
            "baseline_accuracy_pct": 58.75,
            "openflow_accuracy_pct": 91.25,
            "rescued": 26,
            "harmed": 0,
            "composition_disclosure": "32 live Groq + 10 cached Super-2048 fallbacks",
        },
    },
    "general_chat_validation": {
        "externally_validated": False,
        "routing_basis": "6D feasible-set admission + observed-latency/cost telemetry + user preference",
        "evaluation_harness": "computeflow/research/general_chat_eval.py",
        "notice": (
            "Open-ended general chat quality is not certified by math/code/QA benchmarks; "
            "run paired external rubric evaluation before claiming general-chat accuracy gains."
        ),
    },
}


class RoutingRegimeAdvice(BaseModel):
    model_config = ConfigDict(extra="forbid")

    regime: str
    recommended_policy: str
    externally_validated: bool
    primary_mechanism: str
    evidence_summary: str
    honesty_notice: str


def v11_routing_evidence() -> dict[str, Any]:
    """Return the immutable v1.1 empirical evidence and calibration disclosure."""
    return V11_EVIDENCE_MANIFEST


def advise_routing_regime(
    task_profile: TaskProfile,
    budget: ComputeBudget,
    *,
    has_subtasks: bool = False,
    free_local_anchor: bool = False,
) -> RoutingRegimeAdvice:
    """Map a request to its v1.1 evidence-backed operating regime."""
    if has_subtasks:
        return RoutingRegimeAdvice(
            regime="surgical_dag_repair",
            recommended_policy="bard-sr-v1",
            externally_validated=True,
            primary_mechanism="SurgicalDAGState Desc(u) invalidation + 6D DurableBudgetLedger",
            evidence_summary=(
                "Live M5 Ollama Diamond DAGs (r2, pf=40%): -14.7% tokens vs Full Restart, "
                "-8.8% tokens / -17.0% latency vs RECR-D, 0 ledger violations."
            ),
            honesty_notice="Validated on 4-node structured math+JSON DAGs; arbitrary tool graphs need task-specific checks.",
        )

    tight_token_cap = budget.max_total_tokens is not None and budget.max_total_tokens <= 1500
    tight_cost_cap = budget.max_cost_usd is not None and float(budget.max_cost_usd) <= 0.001
    if tight_token_cap or tight_cost_cap:
        return RoutingRegimeAdvice(
            regime="hard_budget_6d_gate",
            recommended_policy="openflow-v1.1",
            externally_validated=True,
            primary_mechanism="Pre-dispatch 6D feasible-set admission gate + fail-closed ledger",
            evidence_summary=(
                "FINAL holdout (N=318, T_max in {750, 1000, 1500}): +65.4 to +66.7 pp rescue "
                "over unfiltered routing with 0 admission violations."
            ),
            honesty_notice="Prevents hard-cap rejections across all tasks; semantic accuracy still depends on feasible models.",
        )

    if free_local_anchor and budget.max_model_calls >= 2:
        return RoutingRegimeAdvice(
            regime="edge_anchor_cascade",
            recommended_policy="compound-v3-mlp",
            externally_validated=True,
            primary_mechanism="Local $0 anchor + V_step + Phi_synth + r3 learned continuation",
            evidence_summary=(
                "FINAL Regime B2 weak-anchor (N=318): +21.4 pp lift (65.4% -> 86.8%); "
                "Logistic r3 saves 9.4% of cloud escalations."
            ),
            honesty_notice="Best when Call 1 runs at $0 on local Ollama/LM Studio before escalating to cloud APIs.",
        )

    if task_profile.family in VALIDATED_TASK_FAMILIES:
        return RoutingRegimeAdvice(
            regime="validated_domain_cascade",
            recommended_policy="openflow-v1.1" if budget.max_model_calls >= 2 else "computeflow-v0",
            externally_validated=True,
            primary_mechanism="Zero-cost V_step structural verification + dual-mode Phi_synth + r3 controller",
            evidence_summary=(
                "Validated on GSM8K (+32.5 pp, 0 harms), multi-domain FINAL fast-pool (+5.0 pp, "
                "-30% to -50% harms), and 55.7 pp V_step separation (6,392 outputs)."
            ),
            honesty_notice=(
                "For unconstrained single-turn pools with a strong calibrated router, single-call "
                "routing slightly leads 2-stage cascades (87.4% vs 85.2-85.9%, p=0.28 NS)."
            ),
        )

    return RoutingRegimeAdvice(
        regime="general_chat_unvalidated",
        recommended_policy="computeflow-v0",
        externally_validated=False,
        primary_mechanism="6D feasible-set admission + observed-latency/cost telemetry",
        evidence_summary=(
            "Budget safety (0 overruns, Stop-on-Unknown) applies universally; "
            "open-ended general-chat quality has not been externally certified."
        ),
        honesty_notice=(
            "General-chat routing uses feasibility, cost, observed speed, and user tier preferences "
            "— not a validated general-chat quality classifier. Use computeflow.research.general_chat_eval "
            "for paired external rubric validation."
        ),
    )
