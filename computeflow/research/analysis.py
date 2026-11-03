"""Paired task-cluster bootstrap and conservative claim transitions from saved artifacts."""

import csv
import json
import math
import random
import statistics
from collections import defaultdict
from pathlib import Path

from computeflow.contracts import RequestStatus
from computeflow.research.data import digest
from computeflow.research.runner import load_protocol, verify_bundle, write_json


def finite_number(value, name: str, *, minimum: float = 0, maximum=None) -> None:
    if (type(value) not in (int, float) or not math.isfinite(value)
            or value < minimum or (maximum is not None and value > maximum)):
        raise ValueError(f"Invalid {name}: expected a finite number in range")


def validate_observations(rows) -> None:
    """Validate analysis inputs before arithmetic; never silently repair evidence."""
    if not isinstance(rows, list):
        raise ValueError("Observations must be a list")  # noqa: TRY004 -- JSON input validation API
    terminal = {s.value for s in RequestStatus} - {"queued", "planning", "executing"}
    identities = {}
    try:
        for row in rows:
            for key in ("task_id", "system", "budget_id", "family", "split"):
                if not isinstance(row[key], str) or not row[key]:
                    raise ValueError(f"Invalid observation {key}")
            if type(row["repeat"]) is not int or row["repeat"] < 0:
                raise ValueError("Invalid repeat index")
            if type(row["score"]) is not int or row["score"] not in (0, 1):
                raise ValueError("Invalid score: expected binary integer")
            if type(row["synthetic"]) is not bool:
                raise ValueError("Invalid synthetic flag")
            result = row["result"]
            if result["status"] not in terminal:
                raise ValueError("Analysis requires terminal result status")
            if result["status"] != "completed" and row["score"] != 0:
                raise ValueError("Failed or abstained outcomes must score zero")
            cost = result["cost_micro_usd"]
            if cost is not None and (type(cost) is not int or cost < 0):
                raise ValueError("Invalid cost: expected nonnegative integer micro-USD or null")
            usage = result.get("usage")
            if (usage is not None and (
                    not isinstance(usage, dict) or usage.get("known") is not True
                    or any(type(usage.get(k)) is not int or usage[k] < 0
                           for k in ("input_tokens", "output_tokens", "reasoning_tokens"))
                    or usage["reasoning_tokens"] > usage["output_tokens"])):
                raise ValueError("Invalid provider usage; unknown usage must remain null")
            if not isinstance(result["cost_basis"], str) or not result["cost_basis"]:
                raise ValueError("Invalid cost basis")
            finite_number(result["elapsed_ms"], "elapsed_ms")
            if "controller_ms" in row:
                finite_number(row["controller_ms"], "controller_ms", maximum=result["elapsed_ms"])
            for key in ("model_calls", "verification_calls"):
                count = result["budget"][key]
                if type(count) is not int or count < 0:
                    raise TypeError(f"Invalid {key}")
            if not isinstance(result["violations"], list) or any(
                    not isinstance(v, str) for v in result["violations"]):
                raise ValueError("Invalid violations")
            for key in ("plans", "evaluations"):
                if not isinstance(result[key], list):
                    raise TypeError(f"Invalid {key}")
                for entry in result[key]:
                    if not isinstance(entry, dict):
                        raise TypeError(f"Invalid {key} entry")
                    for field in ("quality_hat", "quality_lower", "quality_upper"):
                        if entry.get(field) is not None:
                            finite_number(entry[field], field, maximum=1)
                    if (entry.get("quality_lower") is not None and entry.get("quality_upper") is not None
                            and entry["quality_lower"] > entry["quality_upper"]):
                        raise ValueError("Reversed quality interval")
            if "synthetic" in result and type(result["synthetic"]) is not bool:
                raise ValueError("Invalid nested synthetic flag")
            identity = (row.get("benchmark_family", row["family"]), row.get("prompt_sha256"))
            if row["task_id"] in identities and identities[row["task_id"]] != identity:
                raise ValueError("Inconsistent task identity across observations")
            identities[row["task_id"]] = identity
    except (KeyError, TypeError) as error:
        raise ValueError("Malformed observation structure") from error


def quantile(values: list[float], q: float) -> float | None:
    finite_number(q, "quantile", maximum=1)
    for value in values:
        finite_number(value, "quantile value", minimum=-math.inf)
    if not values:
        return None
    values = sorted(values)
    index = (len(values) - 1) * q
    lower = int(index)
    return values[lower] + (values[min(lower + 1, len(values) - 1)] - values[lower]) * (index - lower)


def paired_comparison(rows: list[dict], treatment: str, comparator: str, budget: str,
                      samples: int, seed: int, alpha: float = 0.05) -> dict:
    if treatment == comparator or type(samples) is not int or samples < 200 or not 0 < alpha < 1:
        raise ValueError("Invalid paired comparison configuration")
    clusters = defaultdict(lambda: defaultdict(dict))
    for row in rows:
        if row["budget_id"] == budget and row["system"] in {treatment, comparator}:
            if row["repeat"] in clusters[row["task_id"]][row["system"]]:
                raise ValueError("Duplicate research observation")
            clusters[row["task_id"]][row["system"]][row["repeat"]] = row
    quality, cost, unknown, unpaired = [], [], 0, 0
    provider_tokens, unknown_token_tasks = [], 0
    for task_id in sorted(clusters):
        systems = clusters[task_id]
        left, right = systems.get(treatment, {}), systems.get(comparator, {})
        if not left or not right or set(left) != set(right):
            unpaired += 1
            continue
        repeats = sorted(left)
        quality.append(statistics.mean(left[r]["score"] - right[r]["score"] for r in repeats))
        dollars = [(left[r]["result"]["cost_micro_usd"], right[r]["result"]["cost_micro_usd"])
                   for r in repeats]
        if any(a is None or b is None for a, b in dollars):
            unknown += 1
        else:
            cost.append(statistics.mean((a - b) / 1e6 for a, b in dollars))
        token_pairs = [(left[r]["result"].get("usage"), right[r]["result"].get("usage"))
                       for r in repeats]
        if any(a is None or b is None or not a.get("known", False) or not b.get("known", False)
               for a, b in token_pairs):
            unknown_token_tasks += 1
        else:
            provider_tokens.append(statistics.mean(
                (a["input_tokens"] + a["output_tokens"])
                - (b["input_tokens"] + b["output_tokens"])
                for a, b in token_pairs))

    def interval(values: list[float]) -> dict:
        if len(values) < 2:
            return {"delta": statistics.mean(values) if values else None, "ci": None}
        rng = random.Random(seed)
        means = [statistics.mean(rng.choices(values, k=len(values))) for _ in range(samples)]
        return {"delta": statistics.mean(values),
                "ci": [quantile(means, alpha / 2), quantile(means, 1 - alpha / 2)]}

    return {"treatment": treatment, "comparator": comparator, "budget_id": budget,
            "paired_tasks": len(quality), "unpaired_tasks": unpaired,
            "unknown_cost_tasks": unknown, "quality": interval(quality),
            "cost_usd": interval(cost) if not unknown else {"delta": None, "ci": None},
            "unknown_token_tasks": unknown_token_tasks,
            "provider_tokens": (interval(provider_tokens) if not unknown_token_tasks
                                else {"delta": None, "ci": None}),
            "confidence_level": 1 - alpha, "bootstrap_unit": "task; repeats stay clustered",
            "bootstrap_samples": samples, "expected_draws_per_tail": samples * alpha / 2,
            "constant_quality_differences": bool(quality) and len(set(quality)) == 1,
            "constant_cost_differences": bool(cost) and not unknown and len(set(cost)) == 1,
            "interval_notice": "Constant differences yield degenerate empirical intervals; review sample size, bootstrap tail resolution and sensitivity before scientific claims"}


def calibration_metrics(rows: list[dict]) -> dict:
    pairs = []
    for row in rows:
        estimates = row["result"].get("evaluations", [])
        probability = estimates[-1].get("quality_hat") if estimates else None
        if probability is not None:
            pairs.append((probability, row["score"]))
    bins = []
    for index in range(10):
        group = [(p, y) for p, y in pairs if min(int(p * 10), 9) == index]
        if group:
            bins.append({"bin": index, "n": len(group),
                         "mean_prediction": statistics.mean(p for p, _ in group),
                         "observed_success": statistics.mean(y for _, y in group)})
    return {"scored_predictions": len(pairs), "total_rows": len(rows),
            "brier": statistics.mean((p - y) ** 2 for p, y in pairs) if pairs else None,
            "ece": sum(b["n"] * abs(b["mean_prediction"] - b["observed_success"]) for b in bins) / len(pairs)
            if pairs else None, "bins": bins,
            "notice": "Held-out final-outcome calibration; conditional on rows with estimates"}


def analyze(directory: Path, destination: Path) -> dict:
    if destination.resolve() == directory.resolve() or (destination.exists() and any(destination.iterdir())):
        raise ValueError("Analysis destination must be a new or empty directory outside the input bundle")
    verify_bundle(directory)
    manifest = json.loads((directory / "manifest.json").read_text())
    protocol = load_protocol(directory / "protocol.json")
    if getattr(protocol, "study_phase", "confirmatory") != "confirmatory":
        raise ValueError("Development evaluation cannot support confirmatory claims")
    rows = json.loads((directory / "observations.json").read_text())
    validate_observations(rows)
    if type(manifest.get("synthetic")) is not bool:
        raise ValueError("Invalid manifest synthetic flag")
    if manifest["stage"] != "evaluate" or any(r["split"] != "test" for r in rows):
        raise ValueError("Main analysis accepts held-out evaluation only")
    if manifest["protocol_sha256"] != digest(protocol.model_dump(mode="json")):
        raise ValueError("Protocol identity mismatch")
    provenance_path = directory / "provenance.json"
    provenance_verified = False
    if provenance_path.exists():
        provenance = json.loads(provenance_path.read_text())
        source_files = provenance.get("source_files")
        provenance_verified = (isinstance(source_files, dict) and bool(source_files)
                               and digest(source_files) == provenance.get("source_sha256")
                               == manifest.get("source_sha256"))
        if not provenance_verified:
            raise ValueError("Source provenance identity mismatch")
    expected_tasks = manifest.get("expected_task_ids")
    if expected_tasks is None:
        raise ValueError("Re-export study with explicit held-out task IDs")
    if (not isinstance(expected_tasks, list) or not expected_tasks
            or any(not isinstance(t, str) or not t for t in expected_tasks)
            or len(set(expected_tasks)) != len(expected_tasks)):
        raise ValueError("Expected task IDs must be unique and nonempty")
    expected = {(t, s, repeat, arm.id) for t in expected_tasks for s in protocol.systems
                for repeat in range(protocol.repeats) for arm in protocol.budgets}
    actual = [(r["task_id"], r["system"], r["repeat"], r["budget_id"]) for r in rows]
    if len(actual) != len(set(actual)) or not set(actual).issubset(expected):
        raise ValueError("Duplicate or out-of-protocol evaluation observations")
    if type(manifest["expected_items"]) is not int or manifest["expected_items"] != len(expected):
        raise ValueError("Expected evaluation grid mismatch")
    grid_complete = set(actual) == expected
    table = []
    for system in protocol.systems:
        for arm in protocol.budgets:
            group = [r for r in rows if r["system"] == system and r["budget_id"] == arm.id]
            if not group:
                continue
            known = [r["result"]["cost_micro_usd"] for r in group if r["result"]["cost_micro_usd"] is not None]
            known_usage = [r["result"].get("usage") for r in group
                           if r["result"].get("usage") is not None
                           and r["result"]["usage"].get("known", False)]
            provider_input_tokens = sum(u["input_tokens"] for u in known_usage)
            provider_output_tokens = sum(u["output_tokens"] for u in known_usage)
            latencies = [r["result"]["elapsed_ms"] for r in group]
            dispatch_ms = [sum(e["payload"].get("latency_ms", 0.0) for e in r.get("trace", [])
                               if e.get("event_type") == "settled") for r in group]
            failures = defaultdict(int)
            for row in group:
                if row["result"]["status"] != "completed":
                    failures[row["result"].get("stop_reason", row["result"]["status"])] += 1
            scheduled = len(expected_tasks) * protocol.repeats
            complete = len(group) == scheduled
            table.append({"system": system, "budget_id": arm.id, "rows": len(group),
                          "scheduled_rows": scheduled, "complete": complete,
                          "tasks": len({r["task_id"] for r in group}),
                          "task_success": statistics.mean(r["score"] for r in group) if complete else None,
                          "observed_task_success": statistics.mean(r["score"] for r in group),
                          "coverage": statistics.mean(r["result"]["status"] == "completed" for r in group) if complete else None,
                          "conditional_success": statistics.mean(r["score"] for r in group
                              if r["result"]["status"] == "completed") if any(
                                  r["result"]["status"] == "completed" for r in group) else None,
                          "known_cost_usd": sum(known) / 1e6,
                          "mean_cost_usd": statistics.mean(known) / 1e6 if complete and len(known) == len(group) else None,
                          "unknown_cost_rows": len(group) - len(known),
                          "provider_input_tokens_known": provider_input_tokens,
                          "provider_output_tokens_known": provider_output_tokens,
                          "provider_total_tokens_known": provider_input_tokens + provider_output_tokens,
                          "unknown_usage_rows": len(group) - len(known_usage),
                          "mean_provider_total_tokens": ((provider_input_tokens + provider_output_tokens)
                              / len(group) if complete and len(known_usage) == len(group) else None),
                          "median_latency_ms": statistics.median(latencies),
                          "p95_latency_ms": quantile(latencies, 0.95),
                          "median_dispatch_ms_including_start_pacing": statistics.median(dispatch_ms),
                          "p95_dispatch_ms_including_start_pacing": quantile(dispatch_ms, 0.95),
                          "violations": sum(bool(r["result"]["violations"]) for r in group),
                          "deadline_misses": sum(r["result"]["status"] == "deadline_exceeded" for r in group),
                          "mean_controller_ms": statistics.mean(r["controller_ms"] for r in group)
                          if all("controller_ms" in r for r in group) else None,
                          "median_controller_ms": statistics.median(r["controller_ms"] for r in group)
                          if all("controller_ms" in r for r in group) else None,
                          "p95_controller_ms": quantile([r["controller_ms"] for r in group], 0.95)
                          if all("controller_ms" in r for r in group) else None,
                          "failure_categories": dict(sorted(failures.items())),
                          "model_calls": sum(r["result"]["budget"]["model_calls"] for r in group),
                          "verification_calls": sum(r["result"]["budget"]["verification_calls"] for r in group)})
    comparisons = [paired_comparison(rows, "research-full", system, arm.id,
                                     protocol.bootstrap_samples, protocol.seed,
                                     0.05)
                   for system in protocol.systems if system != "research-full"
                   for arm in protocol.budgets]
    barriers = []
    if not provenance_verified:
        barriers.append("Source provenance manifest missing")
    synthetic = (manifest["synthetic"] or protocol.execution_mode == "mock"
                 or any(m.synthetic for m in protocol.model_snapshot)
                 or any(r["synthetic"] or r["result"].get("synthetic", False)
                        or r["result"]["cost_basis"] == "synthetic_prices" for r in rows))
    if synthetic:
        barriers.append("Synthetic engineering evidence cannot support real-model research claims")
    if manifest["status"] != "completed" or not grid_complete or manifest.get("unresolved_admissions"):
        barriers.append("Incomplete study")
    if not protocol.frozen or protocol.quality_equivalence_margin is None or not protocol.power_decision:
        barriers.append("Missing pilot-informed frozen margin/power decision")
    if not protocol.closest_method_review_complete or not protocol.baseline_adaptations:
        barriers.append("Closest-method reproduction/adaptation protocol not frozen")
    if not protocol.official_model_snapshots_verified:
        barriers.append("Provider/model/price snapshots not verified")
    if any("controller_ms" not in r for r in rows):
        barriers.append("Controller overhead measurement missing")
    if any(r["result"].get("usage") is None or not r["result"]["usage"].get("known", False)
           for r in rows):
        barriers.append("Unknown provider token usage")
    if not synthetic and any(r["result"]["cost_basis"] not in {
            "provider_reported", "user_price_estimate"} for r in rows):
        barriers.append("Unrecognized real-observation cost basis")
    if any(r["result"]["violations"] for r in rows):
        barriers.append("Observed reservation/usage violations require investigation")
    full = [r for r in rows if r["system"] == "research-full"]
    if not full or any(not r["result"]["plans"] for r in full) or any(
                       p.get("estimate_status") != "held_out_cell_calibration"
                       for r in full for p in r["result"]["plans"]):
        barriers.append("Missing or insufficient supported quality estimates")
    if full and any(p.get("calibration_revision") != manifest.get("quality_sha256")
                    or not p.get("calibration_revision") for r in full for p in r["result"]["plans"]):
        barriers.append("Quality plan/calibration identity mismatch")
    primary = [c for c in comparisons if c["comparator"] == protocol.primary_comparator]
    claims = []
    for comparison in primary:
        reasons = list(barriers)
        if comparison["paired_tasks"] < protocol.minimum_test_tasks or comparison["unpaired_tasks"]:
            reasons.append("Insufficient complete independent paired test tasks")
        q_ci, token_ci = comparison["quality"]["ci"], comparison["provider_tokens"]["ci"]
        status = "inconclusive"
        if not reasons and q_ci and token_ci:
            margin = protocol.quality_equivalence_margin
            if q_ci[0] >= -margin and token_ci[1] < 0:
                status = "supported"
            elif q_ci[1] < -margin or token_ci[0] >= 0:
                status = "unsupported"
        claims.append({"claim": "Lower provider-reported token use at non-inferior externally scored task success",
                       "status": status, "budget_id": comparison["budget_id"],
                       "comparison": comparison, "barriers": reasons,
                       "cost_bases": sorted({r["result"]["cost_basis"] for r in rows}),
                       "limitation": "Provider-reported tokens are not dollars, energy, or an audited bill"})
    subgroups = []
    for family in sorted({r.get("benchmark_family", r["family"]) for r in rows}):
        family_rows = [r for r in rows if r.get("benchmark_family", r["family"]) == family]
        for arm in protocol.budgets:
            subgroups.append({"family": family, **paired_comparison(
                family_rows, "research-full", protocol.primary_comparator, arm.id,
                protocol.bootstrap_samples, protocol.seed)})
    frontiers = []
    for entry in table:
        if entry["mean_provider_total_tokens"] is None:
            continue
        dominated = any(other["mean_provider_total_tokens"] is not None and
                        other["mean_provider_total_tokens"] <= entry["mean_provider_total_tokens"] and
                        other["task_success"] >= entry["task_success"] and
                        (other["mean_provider_total_tokens"] < entry["mean_provider_total_tokens"] or
                         other["task_success"] > entry["task_success"]) for other in table)
        if not dominated:
            frontiers.append(entry)
    report = {"version": "research-analysis-v2", "synthetic": synthetic,
              "grid_complete": grid_complete, "expected_rows": len(expected), "observed_rows": len(rows),
              "evidence_notice": "Checksums and operator declarations are not independent authentication",
              "study_identity": {k: manifest[k] for k in (
                  "protocol_sha256", "dataset_sha256", "quality_sha256", "source_sha256")},
              "weighting": "equal task weight; repeats averaged within each task for comparisons",
              "primary_ci": "Task-cluster percentile bootstrap; two-sided 95% interval (97.5% one-sided bound) for each primary outcome",
              "secondary_ci": "Exploratory 95% intervals; no inferential secondary claims",
              "table": table, "comparisons": comparisons, "subgroups": subgroups,
              "frontier": frontiers, "calibration": calibration_metrics(full), "claims": claims,
              "primary_evaluation_complete": bool(claims) and not barriers and all(
                  c["status"] != "inconclusive" for c in claims)}
    destination.mkdir(parents=True, exist_ok=True)
    write_json(destination / "report.json", report)
    with (destination / "table.csv").open("w", newline="") as output:
        if table:
            writer = csv.DictWriter(output, fieldnames=list(table[0]))
            writer.writeheader()
            writer.writerows(table)
    lines = ["# ComputeFlow research claim report", "",
             f"Evidence: {'SYNTHETIC ENGINEERING ONLY' if synthetic else 'declared live observations; provenance requires review'}.",
             "", "All quality scores come from external evaluation after execution.", ""]
    for claim in claims:
        lines.extend([f"- **{claim['status']}** — {claim['claim']} ({claim['budget_id']})."])
        lines.extend(f"  - {reason}" for reason in claim["barriers"])
    if not claims:
        lines.append("No prespecified full-system/primary-comparator contrast is available.")
    lines.extend(["", "Inspect report.json and table.csv for effect sizes, intervals, costs, failures and coverage.",
                  "Exploratory subgroup/ablation intervals do not establish additional confirmatory claims."])
    (destination / "CLAIM_REPORT.md").write_text("\n".join(lines) + "\n")
    from computeflow.research.paper import export_paper
    export_paper(report, destination)
    return report
