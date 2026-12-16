"""CF-131 Durable Ledger vs. Provider Billing-Invoice CSV/JSON Reconciler.

Compares persisted Alembic 0006 `budget_reservations` rows (`settled_tokens`,
`settled_micro_usd`, `state`, `plan_json`) in SQLite or PostgreSQL against exported
provider billing/usage CSV or JSON files (Groq, OpenRouter, NVIDIA NIM, or generic
OpenAI-compatible exports).

Produces a deterministic, SHA-256-checksummed audit receipt quantifying:
  - Per-model and aggregate settled vs. billed tokens & micro-USD
  - Unresolved uncertain reservations (never silently treated as zero cost)
  - Discrepancy ratios, missing/orphan invoice lines, and strict tolerance checks
  - Explicit `invoice_source_kind` labeling (`provider_cash_invoice` vs.
    `upstream_telemetry_export` vs. `free_tier_shadow_export`) so shadow/telemetry
    reconciliations are never misrepresented as audited cash invoices.
"""

from __future__ import annotations

import csv
import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from computeflow.contracts import Plan
from computeflow.storage import ReservationRow, Store

InvoiceSourceKind = Literal[
    "provider_cash_invoice",
    "upstream_telemetry_export",
    "free_tier_shadow_export",
]


@dataclass(frozen=True)
class InvoiceLineItem:
    model_id: str
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    billed_micro_usd: int
    request_count: int = 1
    provider: str = ""
    reference_id: str = ""


def _parse_int(raw: Any, default: int = 0) -> int:
    if raw is None or str(raw).strip() == "":
        return default
    return int(float(str(raw).strip()))


def _parse_usd_to_micro_usd(raw: Any) -> int:
    if raw is None or str(raw).strip() == "":
        return 0
    cleaned = str(raw).strip().lstrip("$")
    try:
        dec = Decimal(cleaned)
    except InvalidOperation as exc:
        raise ValueError(f"Invalid USD amount in invoice: {raw!r}") from exc
    if not dec.is_finite() or dec < 0:
        raise ValueError(f"Non-finite or negative USD amount in invoice: {raw!r}")
    return int((dec * Decimal(1_000_000)).quantize(Decimal(1)))


def parse_invoice_csv(csv_path: Path) -> list[InvoiceLineItem]:
    """Parse Groq, OpenRouter, NVIDIA NIM, or generic provider billing CSV exports."""
    items: list[InvoiceLineItem] = []
    with csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        if not reader.fieldnames:
            raise ValueError(f"Empty or headerless invoice CSV: {csv_path}")
        for row in reader:
            norm = {k.strip().lower(): (v.strip() if isinstance(v, str) else v) for k, v in row.items() if k}
            model_id = (
                norm.get("model")
                or norm.get("model_id")
                or norm.get("model_name")
                or norm.get("sku")
                or "unknown"
            )
            ptok = _parse_int(
                norm.get("prompt_tokens") or norm.get("input_tokens") or norm.get("tokens_prompt")
            )
            ctok = _parse_int(
                norm.get("completion_tokens") or norm.get("output_tokens") or norm.get("tokens_completion")
            )
            ttok_raw = norm.get("total_tokens") or norm.get("tokens_total")
            ttok = _parse_int(ttok_raw) if ttok_raw not in (None, "") else (ptok + ctok)

            if "billed_micro_usd" in norm and norm["billed_micro_usd"] not in (None, ""):
                micro_usd = _parse_int(norm["billed_micro_usd"])
            elif "cost_micro_usd" in norm and norm["cost_micro_usd"] not in (None, ""):
                micro_usd = _parse_int(norm["cost_micro_usd"])
            else:
                usd_raw = (
                    norm.get("cost_usd")
                    or norm.get("billed_usd")
                    or norm.get("total_cost")
                    or norm.get("usage_usd")
                    or norm.get("amount_usd")
                    or "0"
                )
                micro_usd = _parse_usd_to_micro_usd(usd_raw)

            req_cnt = _parse_int(norm.get("requests") or norm.get("request_count") or norm.get("calls"), 1)
            items.append(
                InvoiceLineItem(
                    model_id=str(model_id),
                    prompt_tokens=ptok,
                    completion_tokens=ctok,
                    total_tokens=ttok,
                    billed_micro_usd=micro_usd,
                    request_count=max(1, req_cnt),
                    provider=str(norm.get("provider") or ""),
                    reference_id=str(norm.get("id") or norm.get("request_id") or norm.get("action_id") or ""),
                )
            )
    return items


def parse_invoice_json(json_path: Path) -> list[InvoiceLineItem]:
    """Parse JSON billing/usage export (list of line dicts or dict with `items`/`line_items`)."""
    raw = json.loads(json_path.read_text(encoding="utf-8"))
    rows = raw if isinstance(raw, list) else (raw.get("line_items") or raw.get("items") or raw.get("data") or [])
    items: list[InvoiceLineItem] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        model_id = str(row.get("model") or row.get("model_id") or "unknown")
        ptok = _parse_int(row.get("prompt_tokens") or row.get("input_tokens"))
        ctok = _parse_int(row.get("completion_tokens") or row.get("output_tokens"))
        ttok = _parse_int(row.get("total_tokens"), ptok + ctok)
        if "billed_micro_usd" in row:
            micro = _parse_int(row["billed_micro_usd"])
        elif "cost_micro_usd" in row:
            micro = _parse_int(row["cost_micro_usd"])
        else:
            micro = _parse_usd_to_micro_usd(row.get("cost_usd") or row.get("billed_usd") or 0)
        items.append(
            InvoiceLineItem(
                model_id=model_id,
                prompt_tokens=ptok,
                completion_tokens=ctok,
                total_tokens=ttok,
                billed_micro_usd=micro,
                request_count=max(1, _parse_int(row.get("request_count") or row.get("requests"), 1)),
                provider=str(row.get("provider") or ""),
                reference_id=str(row.get("reference_id") or row.get("action_id") or ""),
            )
        )
    return items


def export_ledger_summary(db_url: str, *, request_id_prefix: str | None = None) -> dict[str, Any]:
    """Extract per-model settled, uncertain, and reserved totals directly from durable storage."""
    store = Store(db_url)
    try:
        with Session(store.engine) as session:
            rows = session.scalars(select(ReservationRow)).all()
    finally:
        store.engine.dispose()

    per_model: dict[str, dict[str, int]] = {}
    totals = {
        "settled_rows": 0,
        "uncertain_rows": 0,
        "reserved_rows": 0,
        "released_unsent_rows": 0,
        "settled_tokens": 0,
        "settled_micro_usd": 0,
        "uncertain_reserved_tokens": 0,
        "uncertain_reserved_micro_usd": 0,
        "settled_original_reserved_tokens": 0,
        "settled_original_reserved_micro_usd": 0,
    }
    for row in rows:
        if request_id_prefix and not row.request_id.startswith(request_id_prefix):
            continue
        plan = Plan.model_validate_json(row.plan_json)
        mid = plan.model_id
        bucket = per_model.setdefault(
            mid,
            {
                "settled_rows": 0,
                "uncertain_rows": 0,
                "settled_tokens": 0,
                "settled_micro_usd": 0,
                "uncertain_reserved_tokens": 0,
                "uncertain_reserved_micro_usd": 0,
                "settled_original_reserved_tokens": 0,
                "settled_original_reserved_micro_usd": 0,
            },
        )
        if row.state == "settled":
            st_tok = int(row.settled_tokens or 0)
            st_usd = int(row.settled_micro_usd or 0)
            totals["settled_rows"] += 1
            totals["settled_tokens"] += st_tok
            totals["settled_micro_usd"] += st_usd
            totals["settled_original_reserved_tokens"] += plan.reserved_tokens
            totals["settled_original_reserved_micro_usd"] += plan.reserved_micro_usd
            bucket["settled_rows"] += 1
            bucket["settled_tokens"] += st_tok
            bucket["settled_micro_usd"] += st_usd
            bucket["settled_original_reserved_tokens"] += plan.reserved_tokens
            bucket["settled_original_reserved_micro_usd"] += plan.reserved_micro_usd
        elif row.state == "uncertain":
            totals["uncertain_rows"] += 1
            totals["uncertain_reserved_tokens"] += plan.reserved_tokens
            totals["uncertain_reserved_micro_usd"] += plan.reserved_micro_usd
            bucket["uncertain_rows"] += 1
            bucket["uncertain_reserved_tokens"] += plan.reserved_tokens
            bucket["uncertain_reserved_micro_usd"] += plan.reserved_micro_usd
        elif row.state == "reserved":
            totals["reserved_rows"] += 1
        elif row.state == "released_unsent":
            totals["released_unsent_rows"] += 1

    return {"totals": totals, "per_model": per_model}


def reconcile_ledger_with_invoice(
    db_url: str,
    invoice_path: Path,
    *,
    invoice_source_kind: InvoiceSourceKind = "provider_cash_invoice",
    request_id_prefix: str | None = None,
    token_tolerance_pct: float = 1.0,
    cost_tolerance_micro_usd: int = 100,
) -> dict[str, Any]:
    """Reconcile durable SQLite/PostgreSQL budget_reservations against an exported billing file."""
    if not invoice_path.exists():
        raise FileNotFoundError(f"Invoice file not found: {invoice_path}")
    invoice_sha256 = hashlib.sha256(invoice_path.read_bytes()).hexdigest()
    items = (
        parse_invoice_json(invoice_path)
        if invoice_path.suffix.lower() == ".json"
        else parse_invoice_csv(invoice_path)
    )
    ledger_summary = export_ledger_summary(db_url, request_id_prefix=request_id_prefix)

    inv_by_model: dict[str, dict[str, int]] = {}
    for it in items:
        b = inv_by_model.setdefault(
            it.model_id,
            {"line_items": 0, "request_count": 0, "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0, "billed_micro_usd": 0},
        )
        b["line_items"] += 1
        b["request_count"] += it.request_count
        b["prompt_tokens"] += it.prompt_tokens
        b["completion_tokens"] += it.completion_tokens
        b["total_tokens"] += it.total_tokens
        b["billed_micro_usd"] += it.billed_micro_usd

    inv_total_tokens = sum(x["total_tokens"] for x in inv_by_model.values())
    inv_total_micro_usd = sum(x["billed_micro_usd"] for x in inv_by_model.values())
    inv_total_requests = sum(x["request_count"] for x in inv_by_model.values())

    lt = ledger_summary["totals"]
    lm = ledger_summary["per_model"]

    all_models = sorted(set(lm) | set(inv_by_model))
    per_model_reconciliation: dict[str, Any] = {}
    for mid in all_models:
        l_row = lm.get(mid, {})
        i_row = inv_by_model.get(mid, {})
        l_tok = int(l_row.get("settled_tokens", 0))
        l_unc_tok = int(l_row.get("uncertain_reserved_tokens", 0))
        l_usd = int(l_row.get("settled_micro_usd", 0))
        l_unc_usd = int(l_row.get("uncertain_reserved_micro_usd", 0))
        i_tok = int(i_row.get("total_tokens", 0))
        i_usd = int(i_row.get("billed_micro_usd", 0))
        tok_delta = i_tok - l_tok
        usd_delta = i_usd - l_usd
        # Upper-bound check: billed <= settled + uncertain_reserved (never breaches held commitment!)
        within_held_envelope = (i_tok <= l_tok + l_unc_tok) and (i_usd <= l_usd + l_unc_usd + cost_tolerance_micro_usd)
        per_model_reconciliation[mid] = {
            "ledger_settled_rows": int(l_row.get("settled_rows", 0)),
            "ledger_uncertain_rows": int(l_row.get("uncertain_rows", 0)),
            "invoice_requests": int(i_row.get("request_count", 0)),
            "ledger_settled_tokens": l_tok,
            "ledger_uncertain_reserved_tokens": l_unc_tok,
            "invoice_total_tokens": i_tok,
            "token_delta_invoice_minus_settled": tok_delta,
            "ledger_settled_micro_usd": l_usd,
            "ledger_uncertain_reserved_micro_usd": l_unc_usd,
            "invoice_billed_micro_usd": i_usd,
            "cost_delta_micro_usd": usd_delta,
            "invoice_within_held_envelope": within_held_envelope,
        }

    total_tok_delta = inv_total_tokens - lt["settled_tokens"]
    total_usd_delta = inv_total_micro_usd - lt["settled_micro_usd"]
    denom_tok = max(1, inv_total_tokens, lt["settled_tokens"])
    token_discrepancy_pct = round(100.0 * abs(total_tok_delta) / denom_tok, 4)

    all_models_within_held = all(v["invoice_within_held_envelope"] for v in per_model_reconciliation.values())
    exact_settled_match = (
        lt["uncertain_rows"] == 0
        and token_discrepancy_pct <= token_tolerance_pct
        and abs(total_usd_delta) <= cost_tolerance_micro_usd
    )

    receipt: dict[str, Any] = {
        "schema": "openflow-invoice-reconciliation-v1",
        "reconciled_at_utc": datetime.now(UTC).isoformat(),
        "invoice_file": str(invoice_path),
        "invoice_file_sha256": invoice_sha256,
        "invoice_source_kind": invoice_source_kind,
        "is_independent_cash_invoice": invoice_source_kind == "provider_cash_invoice",
        "request_id_prefix": request_id_prefix,
        "ledger_totals": lt,
        "invoice_totals": {
            "line_items": len(items),
            "request_count": inv_total_requests,
            "total_tokens": inv_total_tokens,
            "billed_micro_usd": inv_total_micro_usd,
            "billed_usd": f"{Decimal(inv_total_micro_usd) / Decimal(1_000_000):.6f}",
        },
        "reconciliation_summary": {
            "token_delta_invoice_minus_settled": total_tok_delta,
            "token_discrepancy_pct": token_discrepancy_pct,
            "cost_delta_micro_usd": total_usd_delta,
            "cost_delta_usd": f"{Decimal(total_usd_delta) / Decimal(1_000_000):.6f}",
            "unresolved_uncertain_rows": lt["uncertain_rows"],
            "all_models_within_held_envelope": all_models_within_held,
            "exact_settled_match_within_tolerance": exact_settled_match,
            "token_tolerance_pct": token_tolerance_pct,
            "cost_tolerance_micro_usd": cost_tolerance_micro_usd,
        },
        "per_model": per_model_reconciliation,
        "sample_line_items_count": len(items),
    }
    canonical = json.dumps(receipt, sort_keys=True, separators=(",", ":")).encode("utf-8")
    receipt["receipt_sha256"] = hashlib.sha256(canonical).hexdigest()
    return receipt


def write_invoice_csv(path: Path, items: list[InvoiceLineItem]) -> str:
    """Write InvoiceLineItem rows in standard billing-export CSV format and return SHA-256."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "reference_id",
        "provider",
        "model",
        "request_count",
        "prompt_tokens",
        "completion_tokens",
        "total_tokens",
        "cost_usd",
        "billed_micro_usd",
    ]
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        for it in items:
            row = asdict(it)
            writer.writerow(
                {
                    "reference_id": row["reference_id"],
                    "provider": row["provider"],
                    "model": row["model_id"],
                    "request_count": row["request_count"],
                    "prompt_tokens": row["prompt_tokens"],
                    "completion_tokens": row["completion_tokens"],
                    "total_tokens": row["total_tokens"],
                    "cost_usd": f"{Decimal(row['billed_micro_usd']) / Decimal(1_000_000):.6f}",
                    "billed_micro_usd": row["billed_micro_usd"],
                }
            )
    return hashlib.sha256(path.read_bytes()).hexdigest()
