"""Development-only paired rescue/harm cells; no production activation or provider calls."""

import math
from collections import defaultdict
from typing import Literal

from pydantic import Field, model_validator

from computeflow.contracts import (
    ComputeBudget,
    ModelDescriptor,
    Plan,
    PolicyConfig,
    TaskProfile,
    Usage,
)
from computeflow.planner import plan
from computeflow.research.contracts import Strict
from computeflow.research.data import digest
from computeflow.research.quality import bucket


class Action(Strict):
    model_id: str = Field(min_length=1)
    allowance: int = Field(ge=1, le=32768)

    @property
    def key(self) -> tuple[str, int]:
        return self.model_id, self.allowance


class Observation(Strict):
    task_id: str = Field(min_length=1)
    group_id: str = Field(min_length=1)
    split: Literal["train", "calibration", "replay"]
    synthetic: bool
    profile: TaskProfile
    action: Action
    signal: Literal["stop", "length", "error", "json_valid", "json_invalid"]
    score: int = Field(strict=True, ge=0, le=1)
    final_visible: bool = True
    usage: Usage | None = None

    @model_validator(mode="after")
    def valid_failure(self):
        if (self.signal == "error" or not self.final_visible) and self.score:
            raise ValueError("Provider errors or absent final answers cannot be successful outcomes")
        if self.signal == "error" and self.final_visible:
            raise ValueError("Provider error must have final_visible=false")
        return self


class GainCell(Strict):
    train_tasks: int = Field(ge=1)
    calibration_tasks: int = Field(ge=0)
    rescue: float = Field(ge=0, le=1)
    harm: float = Field(ge=0, le=1)
    gain_lower: float = Field(ge=-1, le=1)
    gain_upper: float = Field(ge=-1, le=1)
    supported: bool

    @model_validator(mode="after")
    def coherent(self):
        if self.rescue + self.harm > 1 + 1e-12 or self.gain_lower > self.gain_upper:
            raise ValueError("Incoherent paired probabilities or interval")
        return self

    @property
    def mean(self) -> float:
        return self.rescue - self.harm


class GainArtifact(Strict):
    version: Literal["paired-gain-development-v1"] = "paired-gain-development-v1"
    synthetic: bool
    dataset_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    model_snapshot_sha256: str
    source_rows_sha256: str
    # Opaque hashes are used only for replay-overlap validation, never as features.
    fitting_task_hashes: list[str]
    fitting_group_hashes: list[str]
    actions: list[Action]
    minimum: int = Field(ge=1)
    alpha: float = Field(gt=0, lt=1)
    cells: dict[str, GainCell]

    @property
    def sha256(self) -> str:
        return digest(self.model_dump(mode="json"))


def snapshot(models: tuple[ModelDescriptor, ...]) -> str:
    return digest(sorted([m.model_dump() for m in models], key=lambda m: m["id"]))


def gain_key(task: TaskProfile, source: Action, signal: str, destination: Action) -> str:
    return digest([task.family, bucket(task.difficulty), source.key, signal, destination.key])


def validate_panel(rows: list[Observation], actions: list[Action], *, synthetic: bool,
                   allowed_splits: set[str]) -> dict[str, list[Observation]]:
    declared = {a.key for a in actions}
    if not rows or len(declared) != len(actions) or len(actions) < 2:
        raise ValueError("Nonempty complete panels need at least two unique actions")
    groups, tasks = {}, defaultdict(list)
    for raw in rows:
        # Revalidate nested values even when callers mutated an existing model.
        row = Observation.model_validate(raw.model_dump(mode="json"))
        if row.split not in allowed_splits or row.synthetic != synthetic:
            raise ValueError("Disallowed split or mixed evidence")
        if row.action.key not in declared:
            raise ValueError("Undeclared action")
        identity = (row.task_id, row.split)
        if row.group_id in groups and groups[row.group_id] != identity:
            raise ValueError("Groups must contain exactly one task in exactly one split")
        groups[row.group_id] = identity
        tasks[row.task_id].append(row)
    for panel in tasks.values():
        if len({(r.split, r.group_id, digest(r.profile.model_dump())) for r in panel}) != 1:
            raise ValueError("Task split/group/profile mismatch")
        if len(panel) != len(actions) or {r.action.key for r in panel} != declared:
            raise ValueError("Incomplete panel or repeated action")
    return dict(sorted(tasks.items()))


def fit_gain(rows: list[Observation], dataset_sha256: str,
             models: tuple[ModelDescriptor, ...], actions: list[Action], *,
             minimum: int = 20, alpha: float = 0.05) -> GainArtifact:
    if minimum < 1 or not 0 < alpha < 1:
        raise ValueError("Invalid support or alpha")
    if len({m.id for m in models}) != len(models) or not models:
        raise ValueError("Unique model snapshot required")
    synthetic = models[0].synthetic
    if any(m.synthetic != synthetic for m in models):
        raise ValueError("Mixed model evidence")
    if any(a.model_id not in {m.id for m in models} for a in actions):
        raise ValueError("Unknown action model")
    panels = validate_panel(rows, actions, synthetic=synthetic,
                            allowed_splits={"train", "calibration"})
    if {r.split for r in rows} != {"train", "calibration"}:
        raise ValueError("Both train and calibration are required")
    counts = defaultdict(lambda: {"train": [0]*4, "calibration": [0]*4})
    for panel in panels.values():
        for source in panel:
            for destination in panel:
                if source.action == destination.action:
                    continue
                key = gain_key(source.profile, source.action, source.signal, destination.action)
                # 0 both wrong, 1 rescue, 2 harm, 3 both correct.
                counts[key][source.split][2*source.score + destination.score] += 1
    keys = sorted(k for k, v in counts.items() if sum(v["train"]))
    cells = {}
    for key in keys:
        train, calibration = counts[key]["train"], counts[key]["calibration"]
        nt, nc = sum(train), sum(calibration)
        probabilities = [(calibration[i] + 2*(train[i]+1)/(nt+4))/(nc+2) for i in range(4)]
        supported = nt >= minimum and nc >= minimum
        lower, upper = -1.0, 1.0
        if supported:
            radius = math.sqrt(math.log(4*len(keys)/alpha)/(2*nc))
            rescue, harm = calibration[1]/nc, calibration[2]/nc
            lower = max(0, rescue-radius) - min(1, harm+radius)
            upper = min(1, rescue+radius) - max(0, harm-radius)
        cells[key] = GainCell(train_tasks=nt, calibration_tasks=nc,
                             rescue=probabilities[1], harm=probabilities[2],
                             gain_lower=lower, gain_upper=upper, supported=supported)
    canonical = sorted([r.model_dump(mode="json") for r in rows],
                       key=lambda r: (r["task_id"], r["action"]["model_id"], r["action"]["allowance"]))
    return GainArtifact(synthetic=synthetic, dataset_sha256=dataset_sha256,
                        model_snapshot_sha256=snapshot(models), source_rows_sha256=digest(canonical),
                        fitting_task_hashes=sorted({digest(r.task_id) for r in rows}),
                        fitting_group_hashes=sorted({digest(r.group_id) for r in rows}),
                        actions=sorted(actions, key=lambda a: a.key), minimum=minimum, alpha=alpha,
                        cells=cells)


def select_gain(artifact: GainArtifact, task: TaskProfile, budget: ComputeBudget,
                models: tuple[ModelDescriptor, ...], policy: PolicyConfig, *,
                previous: Plan, signal: str, source_usage_known: bool,
                use_bounds: bool = True) -> Plan | None:
    """Return an estimate only. Caller must reserve before any action execution.

    No labels, task IDs, destination observations or actual destination usage enter
    this boundary. The mean ablation still requires independent cell support.
    """
    if snapshot(models) != artifact.model_snapshot_sha256:
        raise ValueError("Model snapshot mismatch")
    if not source_usage_known or signal == "error":
        return None
    source = Action(model_id=previous.model_id, allowance=previous.max_output_tokens)
    if source not in artifact.actions:
        raise ValueError("Source action not fitted")
    choices = []
    for action in artifact.actions:
        if action == source or (not policy.escalation_enabled and action.model_id != source.model_id):
            continue
        if not policy.adaptive_tokens and action.allowance != source.allowance:
            continue
        cell = artifact.cells.get(gain_key(task, source, signal, action))
        if cell is None or not cell.supported:
            continue
        model = next(m for m in models if m.id == action.model_id)
        candidate = plan(task, budget, (model,), output_allowance=action.allowance,
                         revision=previous.revision+1)
        if candidate is None or candidate.max_output_tokens != action.allowance:
            continue
        gain = cell.gain_lower if use_bounds else cell.mean
        value = gain - policy.quality_cost_weight_per_usd*candidate.reserved_micro_usd/1e6
        value -= policy.quality_token_weight_per_1k*candidate.reserved_tokens/1000
        if value <= policy.minimum_quality_gain:
            continue
        candidate.selection_basis = "paired_gain_lower_bound" if use_bounds else "paired_gain_mean"
        candidate.estimate_status = "synthetic_paired_gain" if artifact.synthetic else "development_paired_gain"
        choices.append((value, -candidate.reserved_micro_usd, action.model_id, action.allowance, candidate))
    if not choices:
        return None
    selected = max(choices, key=lambda c: c[:4])[-1]
    # Gain is a signed difference, not an absolute probability of correctness.
    selected.calibration_revision = artifact.sha256
    return selected
