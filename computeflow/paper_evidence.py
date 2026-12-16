"""Live paper-to-code evidence registry for OpenFlow v2.5.

Binds every architectural mechanism and empirical table in the streamlined manuscript
("OpenFlow: Adaptive Budget Control for Compound AI Workflows", v2.5) directly to
repository modules, automated tests, and immutable SHA-256-checksummed JSON receipts.
Preserves legacy `computeflow/v11_router.py` (`/v1/routing/evidence`) untouched.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]

PAPER_TITLE = "OpenFlow: Adaptive Budget Control for Compound AI Workflows"
PAPER_VERSION = "v2.6"

PRIMARY_RECEIPTS: dict[str, dict[str, Any]] = {
    "local_two_sided_faults": {
        "study": "Local Five-Block Unknown-Usage Study (r6)",
        "path": "experiments/models/live-dag-matched-unknown-r6/cf125_local_r6_report.json",
        "expected_file_sha256": "536b67af46e34f8e93436a3ab4e511d60dec14542814c97906f17a89d61414b5",
    },
    "cloud_scaled_wan": {
        "study": "Scaled Multi-Provider WAN Cloud Study (r10c, N=100)",
        "path": "experiments/models/live-dag-cloud-r10c/cf131_cloud_r10c_report.json",
        "expected_file_sha256": "d56e28d5a0b90697073ac5cba1e4cca3c2223179cd3c4d4145c89a5a2461f1cf",
    },
    "cloud_billing_reconciliation": {
        "study": "Alembic 0006 Ledger-vs.-Billing Reconciliation (r10c, 289 calls)",
        "path": "experiments/models/live-dag-cloud-r10c/r10c_invoice_reconciliation_receipt.json",
        "expected_file_sha256": "c426fc2505d96b1c8f3c645d0ed4762a5e72cb739d9d178c34186671ef939fa7",
    },
    "aci_http_langgraph_sse": {
        "study": "Two-Tier Online ACI, Loopback HTTP LangGraph, & Selective SSE (r9)",
        "path": "experiments/models/cf130-aci-http-langgraph-r9/cf130_r9_report.json",
        "expected_file_sha256": "69ccc7043a05fce62f86736ff789694d4514ef617f064f984078741f8b09d44d",
    },
    "postgres_0006_concurrency": {
        "study": "Live PostgreSQL 16.15 Alembic 0006 Concurrency Verification",
        "path": "docs/CF130_POSTGRES_0006_VERIFICATION_2026-12-01.json",
        "expected_file_sha256": "23c3320821c5859e149a90d440023055c7e41e4a6515fb38a57bbe12db39e740",
    },
    "local_tier_router_r2": {
        "study": "Balanced Local-Worker Tier Routing Study (CF-134 r2, N=180 / 576 gen)",
        "path": "experiments/models/calibrated-tier-router-v2-r2/cf134_training_and_dev_report_r2.json",
        "expected_file_sha256": "b07c00841567ea76cb7f5424c3a948c93034e2d09167da275133a08eb6b2c111",
    },
    "multidomain_replay_holdout": {
        "study": "Frozen Multi-Domain Replay Holdout (r4, N=318)",
        "path": "experiments/models/multidomain-final-confirmatory-r4/final_confirmatory_report.json",
        "expected_file_sha256": "0ddd4a1f9f0a39a4571ef52fdb645ea4cc39e84db82bf7280b75b51357f46068",
    },
    "feasible_fallback_attribution": {
        "study": "Admission-vs.-Ranking Attribution Audit (r7, N=318)",
        "path": "experiments/models/multidomain-feasible-audit-r7/feasible_fallback_r7_report.json",
        "expected_file_sha256": "4f8c0b96a343268188ca783312641ef717c137f1f3391a37d68b0adbe0c715f0",
    },
    "matched_concurrency_local_dag": {
        "study": "Direct End-to-End Matched-Concurrency Local DAG Timing (r4)",
        "path": "experiments/models/live-dag-benchmark-r4/live_dag_matched_r4_report.json",
        "expected_file_sha256": "6c7eea2e385e2f710f64be17e06a1bde638dee0e96b0334b732a0ef74ed31b92",
    },
}

MECHANISM_CODE_MAP: dict[str, dict[str, Any]] = {
    "mechanism_1_ledger_proxy_reconciler": {
        "title": "Atomic 6D Workflow Budget Ledger, Drop-In HTTP/SSE Proxy, & Billing Reconciler",
        "modules": [
            "computeflow/durable_ledger.py",
            "computeflow/research/unknown_usage_policy.py",
            "computeflow/workflow_proxy.py",
            "computeflow/research/invoice_reconciler.py",
            "migrations/versions/0006_reservation_settlement_columns.py",
        ],
        "endpoints": [
            "POST /v1/workflow-proxy/chat/completions",
            "GET /v1/workflow-proxy/workflows/{workflow_id}",
        ],
    },
    "mechanism_2_two_tier_aci": {
        "title": "Reservation-Active Two-Tier Online Adaptive Conformal Inference",
        "modules": [
            "computeflow/adaptive_policy.py",
            "computeflow/workflow_proxy.py",
        ],
        "default_proxy_severe_threshold_tokens": 100,
    },
    "mechanism_3_selective_sse_and_surgical_dag": {
        "title": "Selective Mid-Stream <think> SSE Preemption, Hardened Verification, & Surgical DAG Repair",
        "modules": [
            "computeflow/live_provider.py",
            "computeflow/verifiers.py",
            "computeflow/dag.py",
            "computeflow/agent_workflow.py",
        ],
    },
    "mechanism_4_calibrated_local_tier_router": {
        "title": "Abstention-Aware Conservatively Calibrated Local-Worker Tier Router",
        "modules": [
            "computeflow/calibrated_tier_router.py",
            "computeflow/api.py",
        ],
        "endpoints": [
            "POST /v1/routing/tier-v2/predict",
        ],
        "pinned_selection_sha256": "512382491f0a9ff7a31ec313e1465194651e5b2069aa3e9bc23e574ffea9288f",
    },
}


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def paper_evidence_summary(root: Path = ROOT) -> dict[str, Any]:
    """Return live receipt-verified paper-to-code evidence status."""
    receipts_status: dict[str, dict[str, Any]] = {}
    all_present = True
    all_hashes_ok = True

    for key, spec in PRIMARY_RECEIPTS.items():
        path = root / spec["path"]
        exists = path.exists()
        actual_sha = _sha256_file(path) if exists else None
        expected_sha = spec.get("expected_file_sha256")
        hash_ok = True if expected_sha is None else (actual_sha == expected_sha)
        all_present = all_present and exists
        all_hashes_ok = all_hashes_ok and hash_ok
        receipts_status[key] = {
            "study": spec["study"],
            "path": spec["path"],
            "exists": exists,
            "file_sha256": actual_sha,
            "sha256_verified": hash_ok if expected_sha else None,
        }

    modules_ok = True
    mechanisms_status: dict[str, dict[str, Any]] = {}
    for key, spec in MECHANISM_CODE_MAP.items():
        missing = [m for m in spec["modules"] if not (root / m).exists()]
        modules_ok = modules_ok and (len(missing) == 0)
        mechanisms_status[key] = {**spec, "all_modules_present": len(missing) == 0, "missing_modules": missing}

    proof_path = root / "docs/paper/PAPER_CODE_ALIGNMENT_PROOF_v2.6.json"
    proof_meta: dict[str, Any] = {
        "present": proof_path.exists(),
        "path": "docs/paper/PAPER_CODE_ALIGNMENT_PROOF_v2.6.json",
        "scope": "one_command_verification_of_recorded_results_and_runtime_invariants",
    }
    if proof_path.exists():
        proof_data = json.loads(proof_path.read_text(encoding="utf-8"))
        proof_meta["all_checks_passed"] = bool(proof_data.get("all_checks_passed", False))
        proof_meta["proof_sha256"] = _sha256_file(proof_path)

    return {
        "paper_title": PAPER_TITLE,
        "paper_version": PAPER_VERSION,
        "manuscript_files": {
            "markdown": "docs/paper/COMPUTEFLOW_PAPER_v2.6.md",
            "latex": "paper/manuscript/computeflow_manuscript_v2.6.tex",
            "bibtex": "paper/references_v2.6.bib",
            "docx": "docs/paper/COMPUTEFLOW_PAPER_v2.6.docx",
            "pdf": "docs/paper/COMPUTEFLOW_PAPER_v2.6.pdf",
        },
        "verification_command": "python scripts/verify_paper_claims.py",
        "all_receipts_present": all_present,
        "all_pinned_hashes_verified": all_hashes_ok,
        "all_mechanism_modules_present": modules_ok,
        "mechanisms": mechanisms_status,
        "receipts": receipts_status,
        "alignment_proof": proof_meta,
        "honest_boundaries": {
            "actual_paid_external_api_spend_usd": "0.00",
            "billing_reconciliation_source_kind": "free_tier_shadow_export",
            "independent_paid_cash_invoice_verified": False,
            "local_tier_router_scope": "local Ollama qwen3.5:{0.8b,2b,4b} (+ optional qwen3.5:9b specialist)",
            "legacy_tier_router_deployment_ready": False,
            "human_chat_evaluation_validated": False,
        },
    }
