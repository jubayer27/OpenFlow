"""Compound AI & Step-Verified Micro-Routing evaluation and out-of-fold replay.

Evaluates OpenFlow v0.80's discriminative step-structure verifier, signed-gain
micro-router, and harm-free selective synthesis (Phi_synth) across real
multi-action observation panels without peeking at hidden labels during routing.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from computeflow.micro_router import (
    DEFAULT_STATE_SIGNED_GAIN,
    selective_step_verified_synthesis,
)
from computeflow.research.data import external_score, load_dataset
from computeflow.tools import synthesize_and_normalize
from computeflow.verifiers import verify_step_structure


def exact_mcnemar_two_sided(b: int, c: int) -> float:
    """Exact two-sided binomial McNemar p-value for discordant pairs (b, c)."""
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / (2**n)
    return min(1.0, 2.0 * tail)


def _load_raw_rows(observations_path: Path) -> list[dict[str, Any]]:
    data = json.loads(observations_path.read_text())
    if isinstance(data, list):
        return data
    return data.get("rows") or data.get("observations") or []


def _extract_obs_fields(obs: dict[str, Any]) -> tuple[str | None, str, str | None, int, int, float]:
    """Extract (answer, finish_reason, error, total_tokens, reasoning_tokens, elapsed_ms)."""
    res = obs.get("result", obs)
    answer = res.get("answer")
    evals = res.get("evaluations") or []
    signal = obs.get("signal") or (evals[0].get("signal", "") if evals else "")
    finish_reason = res.get("finish_reason") or (
        "length" if "length" in signal else ("error" if "error" in signal else "stop")
    )
    error = res.get("error")
    usage = res.get("usage") or obs.get("usage") or {}
    total_tokens = int(
        usage.get("total_tokens")
        or (usage.get("input_tokens", 0) + usage.get("output_tokens", 0))
    )
    reasoning_tokens = int(usage.get("reasoning_tokens", 0) or 0)
    elapsed_ms = float(res.get("elapsed_ms") or obs.get("elapsed_ms") or 0.0)
    return answer, finish_reason, error, total_tokens, reasoning_tokens, elapsed_ms


def _canon_model(model_id: str) -> str:
    short = model_id.split(":")[-1]
    if short in ("super-large", "nim-super-large", "nim-nemotron-super"):
        return "super-large"
    if short in ("lightning-medium", "nim-lightning-small", "nim-nemotron-lightning"):
        return "lightning-medium"
    if short in ("groq-oss20b", "oss20-small"):
        return "groq-oss20b"
    return short


def evaluate_v6_compound_panel(
    dataset_manifest_path: Path,
    observations_path: Path,
) -> dict[str, Any]:
    """Run out-of-fold 5-fold cross-validated Compound AI evaluation on the 320-action v6 panel."""
    _, tasks, labels = load_dataset(dataset_manifest_path)
    task_by_id = {t.id: t for t in tasks}
    raw_rows = _load_raw_rows(observations_path)

    panel: dict[str, dict[tuple[str, int], dict[str, Any]]] = {}
    for row in raw_rows:
        tid = row["task_id"]
        if tid not in task_by_id:
            continue
        cap = int(row.get("allowance") or row.get("output_allowance") or row.get("max_output_tokens"))
        key = (_canon_model(row["model_id"]), cap)
        ans, fin, err, tok, rtok, lat = _extract_obs_fields(row)
        task = task_by_id[tid]
        ver = verify_step_structure(
            task.prompt,
            ans,
            fin,
            error=err,
            expected_format=task.expected_format,
            task_family=task.family,
            reasoning_tokens=rtok,
        )
        norm_ans = synthesize_and_normalize(
            task.prompt,
            ans,
            expected_format=task.expected_format,
            task_family=task.family,
        )
        panel.setdefault(tid, {})[key] = {
            "raw_answer": ans,
            "norm_answer": norm_ans,
            "finish_reason": fin,
            "error": err,
            "tokens": tok,
            "latency_ms": lat,
            "verification": ver,
            "raw_correct": external_score(task, ans, labels),
            "norm_correct": external_score(task, norm_ans, labels),
        }

    sorted_tids = sorted(panel.keys())
    fold_of = {tid: idx % 5 for idx, tid in enumerate(sorted_tids)}

    # Out-of-fold signed-gain learning for (super-large@512 -> super-large@2048)
    oof_signed_gains: dict[int, dict[str, float]] = {}
    for held_out_fold in range(5):
        state_diffs: dict[str, list[int]] = {}
        for tid in sorted_tids:
            if fold_of[tid] == held_out_fold:
                continue
            s512 = panel[tid][("super-large", 512)]
            s2048 = panel[tid][("super-large", 2048)]
            st = s512["verification"].state
            synth_ans, _, _ = selective_step_verified_synthesis(
                task_by_id[tid].prompt,
                [
                    (s512["raw_answer"], s512["verification"]),
                    (s2048["raw_answer"], s2048["verification"]),
                ],
                expected_format=task_by_id[tid].expected_format,
                task_family=task_by_id[tid].family,
            )
            synth_corr = external_score(task_by_id[tid], synth_ans, labels)
            diff = synth_corr - s512["raw_correct"]
            state_diffs.setdefault(st, []).append(diff)
        oof_signed_gains[held_out_fold] = {
            st: (sum(vals) / len(vals) if vals else DEFAULT_STATE_SIGNED_GAIN.get(st, 0.0))
            for st, vals in state_diffs.items()
        }

    policies: dict[str, list[dict[str, Any]]] = {
        "static_lightning_512": [],
        "static_lightning_2048": [],
        "static_super_512": [],
        "static_super_2048": [],
        "length_only_escalation": [],
        "unconditional_replace_512_to_2048": [],
        "compound_selective_raw_512_to_2048": [],
        "compound_full_dag_v080": [],
    }

    step_verified_subset_stats = {
        "super_512_step_verified_count": 0,
        "super_512_step_verified_raw_correct": 0,
        "super_512_step_verified_norm_correct": 0,
        "any_step_verified_count": 0,
        "any_step_verified_compound_correct": 0,
        "neither_step_verified_count": 0,
        "neither_step_verified_compound_correct": 0,
    }

    for tid in sorted_tids:
        task = task_by_id[tid]
        l512 = panel[tid].get(("lightning-medium", 512))
        l2048 = panel[tid].get(("lightning-medium", 2048))
        s512 = panel[tid][("super-large", 512)]
        s2048 = panel[tid][("super-large", 2048)]

        if s512["verification"].state == "step_verified":
            step_verified_subset_stats["super_512_step_verified_count"] += 1
            step_verified_subset_stats["super_512_step_verified_raw_correct"] += s512["raw_correct"]
            step_verified_subset_stats["super_512_step_verified_norm_correct"] += s512["norm_correct"]

        synth_sv, _, _ = selective_step_verified_synthesis(
            task.prompt,
            [
                (s512["raw_answer"], s512["verification"]),
                (s2048["raw_answer"], s2048["verification"]),
            ],
            expected_format=task.expected_format,
            task_family=task.family,
        )
        sv_score = external_score(task, synth_sv, labels)
        if s512["verification"].state == "step_verified" or s2048["verification"].state == "step_verified":
            step_verified_subset_stats["any_step_verified_count"] += 1
            step_verified_subset_stats["any_step_verified_compound_correct"] += sv_score
        else:
            step_verified_subset_stats["neither_step_verified_count"] += 1
            step_verified_subset_stats["neither_step_verified_compound_correct"] += sv_score

        if l512:
            policies["static_lightning_512"].append(
                {"tid": tid, "correct": l512["raw_correct"], "tokens": l512["tokens"], "latency_ms": l512["latency_ms"], "calls": 1}
            )
        if l2048:
            policies["static_lightning_2048"].append(
                {"tid": tid, "correct": l2048["raw_correct"], "tokens": l2048["tokens"], "latency_ms": l2048["latency_ms"], "calls": 1}
            )
        policies["static_super_512"].append(
            {"tid": tid, "correct": s512["raw_correct"], "tokens": s512["tokens"], "latency_ms": s512["latency_ms"], "calls": 1}
        )
        policies["static_super_2048"].append(
            {"tid": tid, "correct": s2048["raw_correct"], "tokens": s2048["tokens"], "latency_ms": s2048["latency_ms"], "calls": 1}
        )

        if s512["finish_reason"] == "length":
            policies["length_only_escalation"].append(
                {
                    "tid": tid,
                    "correct": s2048["raw_correct"],
                    "tokens": s512["tokens"] + s2048["tokens"],
                    "latency_ms": s512["latency_ms"] + s2048["latency_ms"],
                    "calls": 2,
                }
            )
        else:
            policies["length_only_escalation"].append(
                {"tid": tid, "correct": s512["raw_correct"], "tokens": s512["tokens"], "latency_ms": s512["latency_ms"], "calls": 1}
            )

        policies["unconditional_replace_512_to_2048"].append(
            {
                "tid": tid,
                "correct": s2048["raw_correct"],
                "tokens": s512["tokens"] + s2048["tokens"],
                "latency_ms": s512["latency_ms"] + s2048["latency_ms"],
                "calls": 2,
            }
        )

        fold = fold_of[tid]
        st = s512["verification"].state
        est_gain = oof_signed_gains[fold].get(st, 0.0)
        should_micro_route_full = st != "step_verified" and est_gain > 0.02
        should_micro_route_raw = (
            st != "step_verified" or not s512["verification"].strict_format_valid
        ) and oof_signed_gains[fold].get(
            "truncated" if s512["finish_reason"] == "length" else st, 0.2
        ) > 0.02

        if not should_micro_route_raw:
            policies["compound_selective_raw_512_to_2048"].append(
                {"tid": tid, "correct": s512["raw_correct"], "tokens": s512["tokens"], "latency_ms": s512["latency_ms"], "calls": 1}
            )
        else:
            raw_ver_512 = (
                s512["verification"].model_copy(update={"state": "truncated"})
                if s512["finish_reason"] == "length"
                else s512["verification"]
            )
            _, best_raw_idx, _ = selective_step_verified_synthesis(
                task.prompt,
                [
                    (s512["raw_answer"], raw_ver_512),
                    (s2048["raw_answer"], s2048["verification"]),
                ],
                expected_format=task.expected_format,
                task_family=task.family,
                apply_normalization=False,
            )
            chosen_raw = s2048["raw_correct"] if best_raw_idx == 1 else s512["raw_correct"]
            policies["compound_selective_raw_512_to_2048"].append(
                {
                    "tid": tid,
                    "correct": chosen_raw,
                    "tokens": s512["tokens"] + s2048["tokens"],
                    "latency_ms": s512["latency_ms"] + s2048["latency_ms"],
                    "calls": 2,
                }
            )

        if not should_micro_route_full:
            policies["compound_full_dag_v080"].append(
                {"tid": tid, "correct": s512["norm_correct"], "tokens": s512["tokens"], "latency_ms": s512["latency_ms"], "calls": 1}
            )
        else:
            cands = [
                (s512["raw_answer"], s512["verification"]),
                (s2048["raw_answer"], s2048["verification"]),
            ]
            synth_full, _, _ = selective_step_verified_synthesis(
                task.prompt,
                cands,
                expected_format=task.expected_format,
                task_family=task.family,
            )
            chosen_full = external_score(task, synth_full, labels)
            policies["compound_full_dag_v080"].append(
                {
                    "tid": tid,
                    "correct": chosen_full,
                    "tokens": s512["tokens"] + s2048["tokens"],
                    "latency_ms": s512["latency_ms"] + s2048["latency_ms"],
                    "calls": 2,
                }
            )

    base_map = {r["tid"]: r["correct"] for r in policies["static_super_512"]}
    summaries: dict[str, Any] = {}
    for name, rows in policies.items():
        if not rows:
            continue
        n = len(rows)
        corr = sum(r["correct"] for r in rows)
        helped = sum(1 for r in rows if r["correct"] == 1 and base_map[r["tid"]] == 0)
        harmed = sum(1 for r in rows if r["correct"] == 0 and base_map[r["tid"]] == 1)
        summaries[name] = {
            "n": n,
            "correct": corr,
            "accuracy": round(corr / n, 4),
            "mean_tokens": round(sum(r["tokens"] for r in rows) / n, 1),
            "mean_latency_ms": round(sum(r["latency_ms"] for r in rows) / n, 1),
            "mean_calls": round(sum(r["calls"] for r in rows) / n, 3),
            "helped_vs_super_512": helped,
            "harmed_vs_super_512": harmed,
            "net_gain_vs_super_512": helped - harmed,
            "mcnemar_p_vs_super_512": round(exact_mcnemar_two_sided(helped, harmed), 6),
        }

    sv_n = step_verified_subset_stats["super_512_step_verified_count"]
    any_sv_n = step_verified_subset_stats["any_step_verified_count"]
    neither_sv_n = step_verified_subset_stats["neither_step_verified_count"]
    step_verified_subset_stats["super_512_step_verified_raw_accuracy"] = (
        round(step_verified_subset_stats["super_512_step_verified_raw_correct"] / sv_n, 4)
        if sv_n
        else 0.0
    )
    step_verified_subset_stats["super_512_step_verified_norm_accuracy"] = (
        round(step_verified_subset_stats["super_512_step_verified_norm_correct"] / sv_n, 4)
        if sv_n
        else 0.0
    )
    step_verified_subset_stats["any_step_verified_compound_accuracy"] = (
        round(step_verified_subset_stats["any_step_verified_compound_correct"] / any_sv_n, 4)
        if any_sv_n
        else 0.0
    )
    step_verified_subset_stats["neither_step_verified_compound_accuracy"] = (
        round(step_verified_subset_stats["neither_step_verified_compound_correct"] / neither_sv_n, 4)
        if neither_sv_n
        else 0.0
    )

    return {
        "dataset": str(dataset_manifest_path),
        "observations": str(observations_path),
        "policies": summaries,
        "step_verified_trajectory_analysis": step_verified_subset_stats,
    }


def evaluate_pilot_cross_provider_panel(
    dataset_manifest_path: Path,
    observations_path: Path,
) -> dict[str, Any]:
    """Evaluate cross-provider Compound Micro-Routing on the 60-action Groq + NVIDIA pilot panel."""
    _, tasks, labels = load_dataset(dataset_manifest_path)
    task_by_id = {t.id: t for t in tasks}
    raw_rows = _load_raw_rows(observations_path)

    panel: dict[str, dict[tuple[str, int], dict[str, Any]]] = {}
    for row in raw_rows:
        tid = row["task_id"]
        if tid not in task_by_id:
            continue
        cap = int(row.get("allowance") or row.get("output_allowance") or row.get("max_output_tokens"))
        key = (_canon_model(row["model_id"]), cap)
        ans, fin, err, tok, rtok, lat = _extract_obs_fields(row)
        task = task_by_id[tid]
        ver = verify_step_structure(
            task.prompt,
            ans,
            fin,
            error=err,
            expected_format=task.expected_format,
            task_family=task.family,
            reasoning_tokens=rtok,
        )
        panel.setdefault(tid, {})[key] = {
            "raw_answer": ans,
            "finish_reason": fin,
            "error": err,
            "tokens": tok,
            "latency_ms": lat,
            "verification": ver,
            "correct": external_score(task, ans, labels),
        }

    sorted_tids = sorted(panel.keys())
    groq_512_rows = []
    super_2048_rows = []
    compound_cross_rows = []

    for tid in sorted_tids:
        task = task_by_id[tid]
        g512 = panel[tid][("groq-oss20b", 512)]
        s2048 = panel[tid][("super-large", 2048)]
        groq_512_rows.append(g512)
        super_2048_rows.append(s2048)

        if g512["verification"].state == "step_verified":
            compound_cross_rows.append(
                {
                    "correct": g512["correct"],
                    "tokens": g512["tokens"],
                    "latency_ms": g512["latency_ms"],
                    "calls": 1,
                }
            )
        else:
            synth_ans, _, _ = selective_step_verified_synthesis(
                task.prompt,
                [
                    (g512["raw_answer"], g512["verification"]),
                    (s2048["raw_answer"], s2048["verification"]),
                ],
                expected_format=task.expected_format,
                task_family=task.family,
            )
            compound_cross_rows.append(
                {
                    "correct": external_score(task, synth_ans, labels),
                    "tokens": g512["tokens"] + s2048["tokens"],
                    "latency_ms": g512["latency_ms"] + s2048["latency_ms"],
                    "calls": 2,
                }
            )

    def _agg(rows: list[dict[str, Any]]) -> dict[str, Any]:
        n = len(rows)
        c = sum(r["correct"] for r in rows)
        return {
            "n": n,
            "correct": c,
            "accuracy": round(c / n, 4),
            "mean_tokens": round(sum(r["tokens"] for r in rows) / n, 1),
            "mean_latency_ms": round(sum(r["latency_ms"] for r in rows) / n, 1),
            "mean_calls": round(sum(r.get("calls", 1) for r in rows) / n, 2),
        }

    return {
        "groq_oss20b_512": _agg(groq_512_rows),
        "nim_super_large_2048": _agg(super_2048_rows),
        "compound_cross_provider_v080": _agg(compound_cross_rows),
    }


def evaluate_v6_heldout_policy_runs(
    dataset_manifest_path: Path,
    observations_path: Path,
) -> dict[str, Any]:
    """Evaluate Compound AI post-verification and normalization on the held-out policy runs."""
    _, tasks, labels = load_dataset(dataset_manifest_path)
    task_by_id = {t.id: t for t in tasks}
    raw_rows = _load_raw_rows(observations_path)

    static_rows = []
    research_v075_rows = []
    compound_v080_rows = []

    for row in raw_rows:
        tid = row["task_id"]
        if tid not in task_by_id:
            continue
        ans, fin, err, tok, rtok, lat = _extract_obs_fields(row)
        res = row.get("result", row)
        if res.get("status") == "provider_failed":
            continue
        task = task_by_id[tid]
        sys_name = row.get("system", "")
        raw_corr = external_score(task, ans, labels) if res.get("status") == "completed" else 0
        if sys_name == "static-router-v0":
            static_rows.append({"tid": tid, "correct": raw_corr, "tokens": tok, "latency_ms": lat})
        elif sys_name == "research-full":
            research_v075_rows.append(
                {"tid": tid, "correct": raw_corr, "tokens": tok, "latency_ms": lat}
            )
            ver = verify_step_structure(
                task.prompt,
                ans,
                fin,
                error=err,
                expected_format=task.expected_format,
                task_family=task.family,
                reasoning_tokens=rtok,
            )
            synth_ans, _, _ = selective_step_verified_synthesis(
                task.prompt,
                [(ans, ver)],
                expected_format=task.expected_format,
                task_family=task.family,
            )
            comp_corr = (
                external_score(task, synth_ans, labels)
                if ver.state in ("step_verified", "unverified_bare")
                else 0
            )
            compound_v080_rows.append(
                {"tid": tid, "correct": comp_corr, "tokens": tok, "latency_ms": lat, "state": ver.state}
            )

    def _sum(rows: list[dict[str, Any]]) -> dict[str, Any]:
        n = len(rows)
        c = sum(r["correct"] for r in rows)
        return {
            "n": n,
            "correct": c,
            "accuracy": round(c / n, 4) if n else 0.0,
            "mean_tokens": round(sum(r["tokens"] for r in rows) / n, 1) if n else 0.0,
            "mean_latency_ms": round(sum(r["latency_ms"] for r in rows) / n, 1) if n else 0.0,
        }

    return {
        "static_router_v0": _sum(static_rows),
        "calibrated_research_full_v075": _sum(research_v075_rows),
        "compound_v080_single_step_recovered": _sum(compound_v080_rows),
        "step_verified_subset_accuracy": round(
            sum(r["correct"] for r in compound_v080_rows if r["state"] == "step_verified")
            / max(1, sum(1 for r in compound_v080_rows if r["state"] == "step_verified")),
            4,
        ),
        "step_verified_subset_count": sum(
            1 for r in compound_v080_rows if r["state"] == "step_verified"
        ),
    }


def evaluate_regression_v2_panel(
    dataset_manifest_path: Path,
    observations_path: Path,
) -> dict[str, Any]:
    """Evaluate Compound Micro-Routing on the 3-model NVIDIA regression-v2 panel."""
    _, tasks, labels = load_dataset(dataset_manifest_path)
    task_by_id = {t.id: t for t in tasks}
    raw_rows = _load_raw_rows(observations_path)

    panel: dict[str, dict[tuple[str, int], dict[str, Any]]] = {}
    for row in raw_rows:
        tid = row["task_id"]
        if tid not in task_by_id:
            continue
        cap = int(row.get("allowance") or row.get("output_allowance") or row.get("max_output_tokens"))
        key = (_canon_model(row["model_id"]), cap)
        ans, fin, err, tok, rtok, lat = _extract_obs_fields(row)
        task = task_by_id[tid]
        ver = verify_step_structure(
            task.prompt,
            ans,
            fin,
            error=err,
            expected_format=task.expected_format,
            task_family=task.family,
            reasoning_tokens=rtok,
        )
        norm_ans = synthesize_and_normalize(
            task.prompt, ans, expected_format=task.expected_format, task_family=task.family
        )
        panel.setdefault(tid, {})[key] = {
            "raw_answer": ans,
            "norm_answer": norm_ans,
            "tokens": tok,
            "latency_ms": lat,
            "verification": ver,
            "correct": external_score(task, norm_ans, labels),
        }

    # Evaluate Lightning-512 -> Super-2048 micro-routing on regression-v2
    l512_rows = []
    compound_rows = []
    for tid in sorted(panel):
        task = task_by_id[tid]
        l512 = panel[tid][("lightning-medium", 512)]
        s2048 = panel[tid][("super-large", 2048)]
        l512_rows.append(l512)
        if l512["verification"].state == "step_verified":
            compound_rows.append(
                {"correct": l512["correct"], "tokens": l512["tokens"], "latency_ms": l512["latency_ms"], "calls": 1}
            )
        else:
            synth_ans, _, _ = selective_step_verified_synthesis(
                task.prompt,
                [
                    (l512["raw_answer"], l512["verification"]),
                    (s2048["raw_answer"], s2048["verification"]),
                ],
                expected_format=task.expected_format,
                task_family=task.family,
            )
            compound_rows.append(
                {
                    "correct": external_score(task, synth_ans, labels),
                    "tokens": l512["tokens"] + s2048["tokens"],
                    "latency_ms": l512["latency_ms"] + s2048["latency_ms"],
                    "calls": 2,
                }
            )

    return {
        "lightning_512_accuracy": round(
            sum(r["correct"] for r in l512_rows) / max(1, len(l512_rows)), 4
        ),
        "compound_lightning_to_super_accuracy": round(
            sum(r["correct"] for r in compound_rows) / max(1, len(compound_rows)), 4
        ),
        "compound_mean_calls": round(
            sum(r["calls"] for r in compound_rows) / max(1, len(compound_rows)), 2
        ),
    }
