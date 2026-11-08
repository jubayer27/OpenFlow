"""Compound AI (OpenFlow v0.80) evaluation & live step-structured verification runner.

1. Computes and exports full reproducible metrics across:
   - 80-task NVIDIA v6 development panel (320 observations)
   - Held-out independent policy evaluation split (nvidia-development-v6/policy-evaluation)
   - 60-action multi-provider Groq + NVIDIA pilot panel (pilot-plan-2026-10-13)
2. Supports running live `compound-v1` controller execution on tasks where
   historical raw prompts collapsed to 1-line unverified guesses, testing
   Node 1 (`build_step_structured_prompt`) + Node 3 (`verify_step_structure`) +
   Node 4 (`decide_micro_route`) + Node 5 (`selective_step_verified_synthesis`)
   end-to-end on real data.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.chdir(ROOT)
os.environ.setdefault("COMPUTEFLOW_VAULT_PATH", str(ROOT / ".computeflow/provider.key"))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from computeflow.contracts import ComputeBudget, ExecuteRequest
from computeflow.controller import execute
from computeflow.generation import GenerationSettings, provider_settings
from computeflow.micro_router import selective_step_verified_synthesis
from computeflow.research.compound_eval import (
    evaluate_pilot_cross_provider_panel,
    evaluate_regression_v2_panel,
    evaluate_v6_compound_panel,
    evaluate_v6_heldout_policy_runs,
    exact_mcnemar_two_sided,
)
from computeflow.research.data import external_score, load_dataset
from computeflow.storage import Store
from computeflow.tools import synthesize_and_normalize
from computeflow.verifiers import verify_step_structure

ROOT = Path(__file__).resolve().parents[1]
V6_MANIFEST = ROOT / "experiments/runs/nvidia-development-v6/development/0/dataset.json"
V6_OBS = ROOT / "experiments/runs/nvidia-development-v6/development/0/collection/observations.json"
HELDOUT_MANIFEST = (
    ROOT / "experiments/runs/nvidia-development-v6/policy-evaluation/development/0/dataset.json"
)
HELDOUT_OBS = (
    ROOT
    / "experiments/runs/nvidia-development-v6/policy-evaluation/development/0/collection/observations.json"
)
PILOT_MANIFEST = ROOT / "experiments/runs/pilot-plan-2026-10-13/dataset.json"
PILOT_OBS = ROOT / "experiments/runs/pilot-plan-2026-10-13/collection/observations.json"
LIVE_OUT_DIR = ROOT / "experiments/runs/compound-v080-live-2026-11-06"
VERIFICATION_OUT = ROOT / "docs/paper/VERIFICATION_v0.80_2026-11-06.json"


async def run_live_compound_resample(limit: int = 45) -> dict:
    """Run live compound-v1 execution on all tasks where Step 1 (Super-512) is not step_verified."""
    LIVE_OUT_DIR.mkdir(parents=True, exist_ok=True)
    cache_path = LIVE_OUT_DIR / "live_compound_observations.json"
    cached: dict[str, dict] = {}
    if cache_path.exists():
        cached = json.loads(cache_path.read_text())

    _, tasks, labels = load_dataset(V6_MANIFEST)
    task_by_id = {t.id: t for t in tasks}
    v6_rows = json.loads(V6_OBS.read_text())
    by_tid: dict[str, dict] = {}
    for r in v6_rows:
        m = r["model_id"].split(":")[-1]
        by_tid.setdefault(r["task_id"], {})[(m, int(r["allowance"]))] = r

    # Identify all 42 tasks where Step 1 (Super-512) was NOT step_verified (100% label-free runtime rule)
    target_tids: list[str] = []
    for tid in sorted(by_tid):
        task = task_by_id[tid]
        s512 = by_tid[tid][("super-large", 512)]
        v1 = verify_step_structure(
            task.prompt,
            s512["result"]["answer"],
            "length" if "length" in s512["signal"] else "stop",
            task_family=task.family,
        )
        if v1.state != "step_verified":
            target_tids.append(tid)

    store = Store("sqlite:///" + str(ROOT / "computeflow.db"))
    settings = GenerationSettings(
        temperature=0.2,
        top_p=0.95,
        enable_thinking=None,
        http_timeout_seconds=90,
        stop_on_provider_error=False,
    )

    executed_now = 0
    with provider_settings(settings):
        for tid in target_tids[:limit]:
            if tid in cached and cached[tid].get("status") == "completed":
                continue
            task = task_by_id[tid]
            req = ExecuteRequest(
                prompt=task.prompt,
                policy="compound-v1",
                execution_mode="live",
                expected_format=task.expected_format,
                task_family=task.family,
                model_pool=[
                    "5b05a66d-c935-4c90-ad63-3ad85067ca44:groq-oss20b",
                ],
                constraints=ComputeBudget(
                    max_cost_usd=Decimal("0.05"),
                    max_latency_ms=90000,
                    max_total_tokens=6144,
                    max_model_calls=2,
                    max_verification_calls=2,
                    accounting_mode="best_effort",
                ),
            )
            res = await execute(req, store, initial_output_allowance=2048)
            score = external_score(task, res.answer, labels)
            cached[tid] = {
                "task_id": tid,
                "status": res.status.value,
                "stop_reason": res.stop_reason,
                "answer": res.answer,
                "score": score,
                "elapsed_ms": res.elapsed_ms,
                "usage": res.usage.model_dump() if res.usage else None,
                "plans": [p.model_dump(mode="json") for p in res.plans],
                "evaluations": [e.model_dump(mode="json") for e in res.evaluations],
            }
            cache_path.write_text(json.dumps(cached, indent=2, sort_keys=True))
            executed_now += 1
            print(
                f"[live compound-v1] {tid}: status={res.status.value} score={score} elapsed={res.elapsed_ms}ms",
                flush=True,
            )
            if res.status.value != "completed":
                await asyncio.sleep(5.0)
            else:
                await asyncio.sleep(1.2)

    store.engine.dispose()

    # Evaluate across all 80 tasks:
    # Policy A (2-step cross-provider micro-route): Super-512 -> live compound-v1 (groq-oss20b@2048) whenever v1 != step_verified
    # Policy B (cascaded step-verified DAG): Super-512 -> Super-2048 -> live compound-v1 whenever v1 != step_verified and v2 != step_verified
    policy_a_rows = []
    policy_b_rows = []
    base_scores = {}

    for tid in sorted(by_tid):
        task = task_by_id[tid]
        s512 = by_tid[tid][("super-large", 512)]
        s2048 = by_tid[tid][("super-large", 2048)]
        base_scores[tid] = int(s512["answer_score"])

        s512_ans = s512["result"]["answer"]
        s512_fin = "length" if "length" in s512["signal"] else "stop"
        s512_tok = int(
            s512["result"]["usage"]["input_tokens"] + s512["result"]["usage"]["output_tokens"]
        )
        s512_lat = float(s512["result"]["elapsed_ms"])
        v1 = verify_step_structure(task.prompt, s512_ans, s512_fin, task_family=task.family)
        s512_norm = synthesize_and_normalize(
            task.prompt, s512_ans, expected_format=task.expected_format, task_family=task.family
        )
        s512_norm_corr = external_score(task, s512_norm, labels)

        s2048_ans = s2048["result"]["answer"]
        s2048_fin = "length" if "length" in s2048["signal"] else "stop"
        s2048_tok = int(
            s2048["result"]["usage"]["input_tokens"] + s2048["result"]["usage"]["output_tokens"]
        )
        s2048_lat = float(s2048["result"]["elapsed_ms"])
        v2 = verify_step_structure(task.prompt, s2048_ans, s2048_fin, task_family=task.family)

        live_row = cached.get(tid)
        live_ok = live_row is not None and live_row.get("status") == "completed"
        if live_ok:
            l_usage = live_row.get("usage") or {}
            l_tok = int(l_usage.get("input_tokens", 0) + l_usage.get("output_tokens", 0))
            l_rtok = int(l_usage.get("reasoning_tokens", 0) or 0)
            l_lat = float(live_row.get("elapsed_ms", 0.0))
            v_live = verify_step_structure(
                task.prompt,
                live_row.get("answer"),
                "stop",
                task_family=task.family,
                reasoning_tokens=l_rtok,
            )

        if v1.state == "step_verified":
            policy_a_rows.append(
                {"tid": tid, "correct": s512_norm_corr, "tokens": s512_tok, "latency_ms": s512_lat, "calls": 1}
            )
            policy_b_rows.append(
                {"tid": tid, "correct": s512_norm_corr, "tokens": s512_tok, "latency_ms": s512_lat, "calls": 1}
            )
        else:
            # Policy A: micro-route directly from Super-512 to live step-structured compound-v1
            if live_ok:
                synth_a, _, _ = selective_step_verified_synthesis(
                    task.prompt,
                    [(s512_ans, v1), (live_row.get("answer"), v_live)],
                    expected_format=task.expected_format,
                    task_family=task.family,
                )
                corr_a = external_score(task, synth_a, labels)
                policy_a_rows.append(
                    {
                        "tid": tid,
                        "correct": corr_a,
                        "tokens": s512_tok + l_tok,
                        "latency_ms": s512_lat + l_lat,
                        "calls": 2,
                    }
                )
            else:
                synth_a, _, _ = selective_step_verified_synthesis(
                    task.prompt,
                    [(s512_ans, v1), (s2048_ans, v2)],
                    expected_format=task.expected_format,
                    task_family=task.family,
                )
                policy_a_rows.append(
                    {
                        "tid": tid,
                        "correct": external_score(task, synth_a, labels),
                        "tokens": s512_tok + s2048_tok,
                        "latency_ms": s512_lat + s2048_lat,
                        "calls": 2,
                    }
                )

            # Policy B: if Super-2048 is step_verified, accept it; if Super-2048 also collapsed, invoke live step-structured compound-v1
            if v2.state == "step_verified" or not live_ok:
                synth_b, _, _ = selective_step_verified_synthesis(
                    task.prompt,
                    [(s512_ans, v1), (s2048_ans, v2)],
                    expected_format=task.expected_format,
                    task_family=task.family,
                )
                policy_b_rows.append(
                    {
                        "tid": tid,
                        "correct": external_score(task, synth_b, labels),
                        "tokens": s512_tok + s2048_tok,
                        "latency_ms": s512_lat + s2048_lat,
                        "calls": 2,
                    }
                )
            else:
                synth_b, _, _ = selective_step_verified_synthesis(
                    task.prompt,
                    [(s512_ans, v1), (s2048_ans, v2), (live_row.get("answer"), v_live)],
                    expected_format=task.expected_format,
                    task_family=task.family,
                )
                policy_b_rows.append(
                    {
                        "tid": tid,
                        "correct": external_score(task, synth_b, labels),
                        "tokens": s512_tok + s2048_tok + l_tok,
                        "latency_ms": s512_lat + s2048_lat + l_lat,
                        "calls": 3,
                    }
                )

    def _summarize(rows: list[dict]) -> dict:
        n = len(rows)
        c = sum(r["correct"] for r in rows)
        helped = sum(1 for r in rows if r["correct"] == 1 and base_scores[r["tid"]] == 0)
        harmed = sum(1 for r in rows if r["correct"] == 0 and base_scores[r["tid"]] == 1)
        return {
            "n": n,
            "correct": c,
            "accuracy": round(c / n, 4),
            "mean_tokens": round(sum(r["tokens"] for r in rows) / n, 1),
            "mean_latency_ms": round(sum(r["latency_ms"] for r in rows) / n, 1),
            "mean_calls": round(sum(r["calls"] for r in rows) / n, 3),
            "helped_vs_super_512": helped,
            "harmed_vs_super_512": harmed,
            "net_gain_vs_super_512": helped - harmed,
            "mcnemar_p_vs_super_512": round(exact_mcnemar_two_sided(helped, harmed), 8),
        }

    live_completed = {k: v for k, v in cached.items() if v.get("status") == "completed"}
    return {
        "target_unverified_step1_tasks": len(target_tids),
        "live_completed_count": len(live_completed),
        "live_executed_now": executed_now,
        "live_step_structured_correct": sum(r["score"] for r in live_completed.values()),
        "live_step_structured_accuracy": (
            round(sum(r["score"] for r in live_completed.values()) / len(live_completed), 4)
            if live_completed
            else 0.0
        ),
        "compound_2step_live_micro_route_80": _summarize(policy_a_rows),
        "compound_3step_verified_dag_80": _summarize(policy_b_rows),
    }


def main() -> None:
    mode = sys.argv[1] if len(sys.argv) > 1 else "offline"
    v6_report = evaluate_v6_compound_panel(V6_MANIFEST, V6_OBS)
    heldout_report = evaluate_v6_heldout_policy_runs(HELDOUT_MANIFEST, HELDOUT_OBS)
    pilot_report = evaluate_pilot_cross_provider_panel(PILOT_MANIFEST, PILOT_OBS)

    live_report = None
    if mode == "live":
        limit = int(sys.argv[2]) if len(sys.argv) > 2 else 25
        live_report = asyncio.run(run_live_compound_resample(limit=limit))

    bundle = {
        "version": "v0.80",
        "date": "2026-11-06",
        "v6_development_80_panel": v6_report,
        "v6_heldout_policy_evaluation": heldout_report,
        "pilot_cross_provider_60_panel": pilot_report,
        "live_compound_step_structured_resample": live_report,
    }
    VERIFICATION_OUT.write_text(json.dumps(bundle, indent=2, sort_keys=True))
    print(json.dumps(bundle, indent=2))


if __name__ == "__main__":
    main()
