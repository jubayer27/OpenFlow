"""CF-088: explicit class reliability checks; unavailable evidence never passes."""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from statistics import NormalDist


def balanced_training_weights(targets, groups, classes):
    if len(targets) != len(groups) or not groups or len(set(classes)) != len(classes):
        raise ValueError("Invalid TRAIN weights input")
    counts = Counter(groups)
    mass = {c: 0.0 for c in classes}
    for target, group in zip(targets, groups):
        if target not in mass:
            raise ValueError("Unsupported TRAIN class")
        mass[target] += 1 / counts[group]
    if any(value <= 0 for value in mass.values()):
        raise ValueError("Missing TRAIN class")
    raw = [1 / (counts[g] * mass[c]) for c, g in zip(targets, groups)]
    scale = len(raw) / sum(raw)
    return [value * scale for value in raw]


def wilson_lower(successes, n, z):
    if n == 0:
        return 0.0
    p = successes / n
    return (p + z * z / (2 * n) - z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))) / (
        1 + z * z / n
    )


def class_diagnostics(targets, predicted, groups, classes):
    if len(targets) != len(predicted) or len(targets) != len(groups) or not targets:
        raise ValueError("Invalid diagnostic input")
    if any(c not in classes for c in [*targets, *predicted]):
        raise ValueError("Unsupported diagnostic class")
    result = {}
    z = NormalDist().inv_cdf(1 - 0.05 / len(classes))
    for c in classes:
        true_indices = [i for i, v in enumerate(targets) if v == c]
        predicted_indices = [i for i, v in enumerate(predicted) if v == c]
        cluster_correct = defaultdict(list)
        for i in predicted_indices:
            cluster_correct[groups[i]].append(targets[i] == c)
        successes = sum(all(values) for values in cluster_correct.values())
        result[str(c)] = {
            "true_rows": len(true_indices),
            "predicted_rows": len(predicted_indices),
            "recall": sum(predicted[i] == c for i in true_indices) / len(true_indices)
            if true_indices
            else 0.0,
            "true_groups": len({groups[i] for i in true_indices}),
            "predicted_groups": len(cluster_correct),
            "all_correct_predicted_groups": successes,
            "simultaneous_group_precision_lower": wilson_lower(successes, len(cluster_correct), z),
        }
    return result


def readiness(diagnostics, macro_f1, *, artifact_and_budget_tests_passed=False):
    reasons = []
    if not artifact_and_budget_tests_passed:
        reasons.append("artifact_and_budget_acceptance_not_completed")
    if macro_f1 < 0.6:
        reasons.append("calibration_macro_f1_below_0.6")
    for c, row in sorted(diagnostics.items()):
        if row["recall"] < 0.5:
            reasons.append(f"class_{c}_recall_below_0.5")
        if row["true_groups"] < 10 or row["predicted_groups"] < 10:
            reasons.append(f"class_{c}_independent_calibration_support_below_10")
        if row["simultaneous_group_precision_lower"] < 0.8:
            reasons.append(f"class_{c}_precision_lower_bound_below_0.8")
    # These observations cannot be inferred from source-tier labels or a local test.
    reasons += [
        "independent_final_evaluation_not_performed",
        "current_worker_identity_cap_quality_transfer_unvalidated",
        "registry_and_workspace_accounting_acceptance_incomplete",
    ]
    return {
        "schema": "tier-deployment-readiness-v1",
        "deployment_ready": False,
        "reasons": reasons,
        "calibration_class_diagnostics": diagnostics,
        "scope": "source-tier development evidence only",
        "live_activation_supported": False,
    }
