"""CF-131 unit and receipt tests for Durable Ledger vs. Provider Billing-Invoice Reconciler."""

from __future__ import annotations

import json
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

from computeflow.contracts import ComputeBudget, ModelDescriptor, Plan, Usage
from computeflow.durable_ledger import DurableBudgetLedger
from computeflow.research.invoice_reconciler import (
    InvoiceLineItem,
    export_ledger_summary,
    parse_invoice_csv,
    parse_invoice_json,
    reconcile_ledger_with_invoice,
    write_invoice_csv,
)
from computeflow.storage import Store

ROOT = Path(__file__).resolve().parents[1]


def _seed_sample_ledger(db_path: Path) -> tuple[str, list[InvoiceLineItem]]:
    db_url = f"sqlite:///{db_path}"
    store = Store(db_url)
    groq = ModelDescriptor(
        id="openai/gpt-oss-20b",
        provider="groq",
        tier="medium",
        context_limit=131072,
        output_limit=8192,
        input_micro_usd_per_1k=75,
        output_micro_usd_per_1k=300,
        price_snapshot_id="test-groq",
        synthetic=False,
    )
    nim = ModelDescriptor(
        id="nvidia/nemotron-3.5-bolt-e4b",
        provider="nvidia",
        tier="small",
        context_limit=131072,
        output_limit=4096,
        input_micro_usd_per_1k=100,
        output_micro_usd_per_1k=300,
        price_snapshot_id="test-nim",
        synthetic=False,
    )
    ledger = DurableBudgetLedger(
        ComputeBudget(max_total_tokens=5000, max_cost_usd=Decimal("0.01"), max_model_calls=10, max_latency_ms=60000),
        store,
        "req-reconcile-01",
    )
    assert ledger.reserve(
        "a1",
        Plan(
            model_id=groq.id,
            tier="medium",
            estimated_input_tokens=200,
            max_output_tokens=300,
            reserved_tokens=500,
            reserved_micro_usd=200,
            reason="step_b",
        ),
    )
    ledger.settle("a1", Usage(input_tokens=180, output_tokens=220, reasoning_tokens=60), groq)

    assert ledger.reserve(
        "a2",
        Plan(
            model_id=nim.id,
            tier="small",
            estimated_input_tokens=150,
            max_output_tokens=150,
            reserved_tokens=300,
            reserved_micro_usd=100,
            reason="step_c",
        ),
    )
    ledger.settle("a2", Usage(input_tokens=120, output_tokens=80), nim)

    # Exact micro-USD matching estimate_cost: groq (180*75 + 220*300)/1000 = 80; nim (120*100 + 80*300)/1000 = 36
    lines = [
        InvoiceLineItem(
            model_id=groq.id,
            prompt_tokens=180,
            completion_tokens=220,
            total_tokens=400,
            billed_micro_usd=80,
            request_count=1,
            provider="groq",
            reference_id="inv-1",
        ),
        InvoiceLineItem(
            model_id=nim.id,
            prompt_tokens=120,
            completion_tokens=80,
            total_tokens=200,
            billed_micro_usd=36,
            request_count=1,
            provider="nvidia",
            reference_id="inv-2",
        ),
    ]
    return db_url, lines


def test_exact_csv_reconciliation_and_cli(tmp_path: Path) -> None:
    db_url, lines = _seed_sample_ledger(tmp_path / "ledger.sqlite3")
    inv_csv = tmp_path / "provider_invoice.csv"
    write_invoice_csv(inv_csv, lines)

    receipt = reconcile_ledger_with_invoice(
        db_url,
        inv_csv,
        invoice_source_kind="free_tier_shadow_export",
        token_tolerance_pct=0.01,
        cost_tolerance_micro_usd=1,
    )
    s = receipt["reconciliation_summary"]
    assert s["exact_settled_match_within_tolerance"] is True
    assert s["token_delta_invoice_minus_settled"] == 0
    assert s["cost_delta_micro_usd"] == 0
    assert s["all_models_within_held_envelope"] is True
    assert receipt["invoice_source_kind"] == "free_tier_shadow_export"
    assert len(receipt["receipt_sha256"]) == 64

    # Verify CLI entrypoint writes identical schema
    out_json = tmp_path / "cli_receipt.json"
    proc = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts/reconcile_provider_invoice.py"),
            "--db-url",
            db_url,
            "--invoice",
            str(inv_csv),
            "--source-kind",
            "free_tier_shadow_export",
            "--out",
            str(out_json),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    cli_data = json.loads(out_json.read_text(encoding="utf-8"))
    assert cli_data["reconciliation_summary"]["exact_settled_match_within_tolerance"] is True


def test_provider_csv_schema_variants_openrouter_groq_nim(tmp_path: Path) -> None:
    or_csv = tmp_path / "openrouter.csv"
    or_csv.write_text(
        "model_name,tokens_prompt,tokens_completion,total_cost,calls,provider,id\n"
        "openai/gpt-oss-20b,1000,500,$0.000225,2,openrouter,or-1\n",
        encoding="utf-8",
    )
    items = parse_invoice_csv(or_csv)
    assert len(items) == 1
    assert items[0].model_id == "openai/gpt-oss-20b"
    assert items[0].total_tokens == 1500
    assert items[0].billed_micro_usd == 225
    assert items[0].request_count == 2

    json_path = tmp_path / "nim_billing.json"
    json_path.write_text(
        json.dumps(
            {
                "items": [
                    {
                        "model": "nvidia/nemotron-3.5-bolt-e4b",
                        "input_tokens": 250,
                        "output_tokens": 100,
                        "cost_usd": "0.000055",
                        "requests": 1,
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    j_items = parse_invoice_json(json_path)
    assert len(j_items) == 1
    assert j_items[0].total_tokens == 350
    assert j_items[0].billed_micro_usd == 55


def test_out_of_tolerance_discrepancy_and_uncertain_envelope_detected(tmp_path: Path) -> None:
    db_path = tmp_path / "uncertain.sqlite3"
    db_url = f"sqlite:///{db_path}"
    store = Store(db_url)
    groq = ModelDescriptor(
        id="openai/gpt-oss-20b",
        provider="groq",
        tier="medium",
        context_limit=131072,
        output_limit=8192,
        input_micro_usd_per_1k=75,
        output_micro_usd_per_1k=300,
        price_snapshot_id="test-groq",
        synthetic=False,
    )
    ledger = DurableBudgetLedger(
        ComputeBudget(max_total_tokens=2000, max_cost_usd=Decimal("0.01"), max_model_calls=5, max_latency_ms=60000),
        store,
        "req-uncertain-01",
    )
    assert ledger.reserve(
        "u1",
        Plan(
            model_id=groq.id,
            tier="medium",
            estimated_input_tokens=100,
            max_output_tokens=400,
            reserved_tokens=500,
            reserved_micro_usd=130,
            reason="uncertain_call",
        ),
    )
    # Settle with unknown usage -> stays uncertain (held_tokens = 500, settled_tokens = 0)
    ledger.settle("u1", None, groq)

    summary = export_ledger_summary(db_url)
    assert summary["totals"]["uncertain_rows"] == 1
    assert summary["totals"]["uncertain_reserved_tokens"] == 500

    # Invoice shows 350 tokens (within upper bound 500, but fails exact settled check because unresolved!)
    inv_csv = tmp_path / "inv_uncertain.csv"
    write_invoice_csv(
        inv_csv,
        [
            InvoiceLineItem(
                model_id=groq.id,
                prompt_tokens=100,
                completion_tokens=250,
                total_tokens=350,
                billed_micro_usd=83,
                request_count=1,
            )
        ],
    )
    rec = reconcile_ledger_with_invoice(db_url, inv_csv, invoice_source_kind="provider_cash_invoice")
    assert rec["reconciliation_summary"]["all_models_within_held_envelope"] is True
    assert rec["reconciliation_summary"]["unresolved_uncertain_rows"] == 1
    assert rec["reconciliation_summary"]["exact_settled_match_within_tolerance"] is False

    # Invoice exceeding reserved upper bound (900 > 500) must flag upper-envelope breach!
    inv_breach = tmp_path / "inv_breach.csv"
    write_invoice_csv(
        inv_breach,
        [
            InvoiceLineItem(
                model_id=groq.id,
                prompt_tokens=400,
                completion_tokens=500,
                total_tokens=900,
                billed_micro_usd=300,
                request_count=1,
            )
        ],
    )
    rec_breach = reconcile_ledger_with_invoice(db_url, inv_breach, invoice_source_kind="provider_cash_invoice")
    assert rec_breach["reconciliation_summary"]["all_models_within_held_envelope"] is False
    assert rec_breach["reconciliation_summary"]["exact_settled_match_within_tolerance"] is False


def test_cf131_r10c_receipt_integrity_when_present() -> None:
    report_path = ROOT / "experiments/models/live-dag-cloud-r10c/cf131_cloud_r10c_report.json"
    if not report_path.exists():
        return
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["task_id"] == "CF-131"
    assert report["n_workflows"] == 100
    assert report["n_pairs"] == 50
    assert report["actual_paid_usd"] == 0.0
    assert report["summary"]["total_overruns"] == 0
    assert report["summary"]["total_ledger_violations"] == 0
    assert report["summary"]["total_pre_violation_invariant_failures"] == 0
    assert report["invoice_reconciliation"]["summary"]["exact_settled_match_within_tolerance"] is True
    assert report["invoice_reconciliation"]["summary"]["token_delta_invoice_minus_settled"] == 0
    assert report["invoice_reconciliation"]["summary"]["cost_delta_micro_usd"] == 0
    assert report["invoice_reconciliation"]["summary"]["all_models_within_held_envelope"] is True
