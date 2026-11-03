"""Empirical conditional action estimates with disjoint calibration and finite-sample bounds.

This deliberately small estimator is a research baseline, not an optimality theorem.
Only aggregate fitted parameters enter runtime; no task labels or responses do.
"""

import math
from collections import defaultdict
from pathlib import Path

from pydantic import Field

from computeflow.contracts import ComputeBudget, ModelDescriptor, Plan, PolicyConfig, TaskProfile
from computeflow.planner import plan
from computeflow.research.contracts import Strict
from computeflow.research.data import digest


class Cell(Strict):
    train_tasks: int = Field(ge=1)
    calibration_tasks: int = Field(ge=0)
    train_probability: float = Field(ge=0, le=1)
    probability: float = Field(ge=0, le=1)
    lower: float = Field(ge=0, le=1)
    upper: float = Field(ge=0, le=1)
    supported: bool


class QualityArtifact(Strict):
    version: str = "empirical-conditional-v1"
    synthetic: bool
    dataset_sha256: str
    model_snapshot_sha256: str
    source_rows_sha256: str
    minimum_cell_tasks: int = Field(ge=1)
    output_allowances: list[int]
    action_cells: dict[str, Cell]
    response_cells: dict[str, Cell]

    @property
    def sha256(self) -> str:
        return digest(self.model_dump())


def bucket(difficulty: float) -> str:
    return "easy" if difficulty < 0.3 else "medium" if difficulty < 0.7 else "hard"


def source_key(model_id: str, allowance: int, signal: str) -> str:
    return digest([model_id, allowance, signal])


def cell_key(family: str, difficulty: float, model_id: str, allowance: int, context: str) -> str:
    return digest([family, bucket(difficulty), model_id, allowance, context])


def wilson(successes: int, n: int) -> tuple[float, float]:
    if n == 0:
        return 0.0, 1.0
    z = 1.959963984540054
    p = successes / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    radius = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return max(0.0, centre - radius), min(1.0, centre + radius)


def fit_quality(rows: list[dict], dataset_sha256: str, models: list[ModelDescriptor],
                allowances: list[int], minimum: int, synthetic: bool) -> QualityArtifact:
    if not rows or any(row["split"] not in {"train", "calibration"} for row in rows):
        raise ValueError("Only independent train/calibration observations may fit quality estimates")
    task_splits, identities = {}, set()
    by_task = defaultdict(list)
    for row in rows:
        if row.get("synthetic") is not synthetic or row["score"] not in (0, 1):
            raise ValueError("Invalid or mixed calibration evidence")
        identity = (row["task_id"], row["model_id"], row["allowance"])
        if identity in identities:
            raise ValueError("Repeated observations cannot inflate independent calibration counts")
        identities.add(identity)
        if row["task_id"] in task_splits and task_splits[row["task_id"]] != row["split"]:
            raise ValueError("Task split overlap")
        task_splits[row["task_id"]] = row["split"]
        by_task[row["task_id"]].append(row)
    if set(task_splits.values()) != {"train", "calibration"}:
        raise ValueError("Both training and disjoint calibration observations are required")
    action_groups, response_groups = defaultdict(list), defaultdict(list)
    for row in rows:
        args = (row["family"], row["difficulty"], row["model_id"], row["allowance"])
        action_groups[cell_key(*args, "initial")].append(row)
        response_groups[cell_key(*args, row["signal"])].append(row)
        if row["signal"] in {"json_valid", "json_invalid"}:
            response_groups[cell_key(*args, "stop")].append(row)
        # Factorial pilot outputs permit conditioning destination success on an observable
        # previous action's signal, without conditioning on its hidden correctness label.
        for previous in by_task[row["task_id"]]:
            signals = {previous["signal"]}
            if previous["signal"] in {"json_valid", "json_invalid"}:
                signals.add("stop")
            for signal in signals:
                context = source_key(previous["model_id"], previous["allowance"], signal)
                action_groups[cell_key(*args, context)].append(row)

    def estimate(group: list[dict]) -> Cell | None:
        train = [r for r in group if r["split"] == "train"]
        calibration = [r for r in group if r["split"] == "calibration"]
        if not train:
            return None
        prior = (sum(r["score"] for r in train) + 1) / (len(train) + 2)
        successes = sum(r["score"] for r in calibration)
        supported = len(train) >= minimum and len(calibration) >= minimum
        lower, upper = wilson(successes, len(calibration)) if supported else (0.0, 1.0)
        probability = (successes + 2 * prior) / (len(calibration) + 2)
        return Cell(train_tasks=len(train), calibration_tasks=len(calibration),
                    train_probability=prior, probability=probability,
                    lower=lower, upper=upper, supported=supported)

    def cells(groups) -> dict:
        return {key: fitted for key, group in groups.items() if (fitted := estimate(group))}

    return QualityArtifact(synthetic=synthetic, dataset_sha256=dataset_sha256,
                           model_snapshot_sha256=digest(sorted(
                               [m.model_dump() for m in models], key=lambda m: m["id"])),
                           source_rows_sha256=digest(rows), minimum_cell_tasks=minimum,
                           output_allowances=allowances, action_cells=cells(action_groups),
                           response_cells=cells(response_groups))


def load_quality(path: Path) -> QualityArtifact:
    return QualityArtifact.model_validate_json(path.read_text())


def response_estimate(artifact: QualityArtifact, task: TaskProfile, selected: Plan,
                      signal: str) -> Cell | None:
    return artifact.response_cells.get(cell_key(task.family, task.difficulty, selected.model_id,
                                                selected.max_output_tokens, signal))


def select_action(artifact: QualityArtifact, task: TaskProfile, budget: ComputeBudget,
                  models: tuple[ModelDescriptor, ...], policy: PolicyConfig, *,
                  previous: Plan | None = None, signal: str = "initial", revision: int = 1,
                  current_quality: tuple[float, float, float] | None = None) -> Plan | None:
    choices = []
    context = "initial" if previous is None else source_key(
        previous.model_id, previous.max_output_tokens, signal)
    allowances = artifact.output_allowances
    if not policy.adaptive_tokens:
        allowances = [previous.max_output_tokens if previous else allowances[0]]
    for model in models:
        if previous is not None and not policy.escalation_enabled and model.id != previous.model_id:
            continue
        for allowance in allowances:
            # Do not repeat an identical failed action and call it adaptation.
            if previous and (model.id, allowance) == (previous.model_id, previous.max_output_tokens):
                continue
            candidate = plan(task, budget, (model,), output_allowance=allowance, revision=revision)
            if candidate is None or candidate.max_output_tokens != allowance:
                continue
            prediction = artifact.action_cells.get(cell_key(
                task.family, task.difficulty, model.id, allowance, context))
            if prediction is None:
                continue
            quality = prediction.lower if policy.uncertainty_enabled else prediction.probability
            objective = quality - policy.quality_cost_weight_per_usd * candidate.reserved_micro_usd / 1e6
            objective -= policy.quality_token_weight_per_1k * candidate.reserved_tokens / 1000
            if current_quality is not None:
                stop_quality = current_quality[2] if policy.uncertainty_enabled else current_quality[0]
                if objective - stop_quality <= policy.minimum_quality_gain:
                    continue
            candidate.quality_hat = prediction.probability
            candidate.quality_lower = prediction.lower
            candidate.quality_upper = prediction.upper
            candidate.selection_basis = (
                "conditional_quality_lower_bound_minus_reserved_tokens"
                if policy.quality_token_weight_per_1k
                else "conditional_quality_lower_bound_minus_reserved_cost"
            )
            candidate.estimate_status = (
                "synthetic_calibration" if artifact.synthetic else
                "held_out_cell_calibration" if prediction.supported else "insufficient_calibration"
            )
            candidate.verification = "local_json_selective" if policy.verification_mode == "selective" else "local_json"
            choices.append((objective, -candidate.reserved_micro_usd, model.id, allowance, candidate))
    if not choices:
        return None
    selected = max(choices, key=lambda c: c[:4])[-1]
    # Artifact hashing serializes every fitted cell. Only the winning action
    # needs this identity; computing it per candidate scales quadratically.
    selected.calibration_revision = artifact.sha256
    return selected
