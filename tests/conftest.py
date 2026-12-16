"""Skip checks of frozen study records in checkouts that do not include those records."""

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
V3 = "experiments/models/multidomain-controllers-r3/mlp-v3.json"
NEEDS = {
    "test_v22_manuscript_and_bibtex_programmatic_receipt_audit": "docs/paper/COMPUTEFLOW_PAPER_v2.2.md",
    "test_exact_csv_reconciliation_and_cli": "scripts/reconcile_provider_invoice.py",
    "test_real_data_compound_evaluation_panels": "experiments/runs/nvidia-development-v6",
    "test_local_llm_endpoints_discovery_and_hybrid_v2_chat_routing": V3,
    "test_cf111_final_confirmatory_and_live_dag_receipts_integrity": (
        "experiments/models/multidomain-final-confirmatory-r4"
    ),
    "test_v11_r3_controllers_low_confidence_transition_and_evidence_endpoint": V3,
    "test_cf162_r1_frozen_protocol_and_eoht_receipt": (
        "docs/research-review/CF162_ALLOWANCE_SIM_R1_PROTOCOL.json"
    ),
    "test_frozen_report_matches_its_protocol_and_hashes": (
        "docs/research-review/CF165_LATE_USAGE_R0_PROTOCOL.json"
    ),
    "test_cf175_r1_frozen_protocol_and_report_integrity": (
        "docs/research-review/CF175_OBSERVATIONAL_HOLD_LATE_USAGE_R1_PROTOCOL.json"
    ),
}


def pytest_collection_modifyitems(items):
    for item in items:
        record = NEEDS.get(item.name)
        if record and not (ROOT / record).exists():
            item.add_marker(pytest.mark.skip(reason=f"Study record not included: {record}"))
