"""Strict research manifests. Draft plans are distinct from frozen evidence."""

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from computeflow.contracts import ComputeBudget, ModelDescriptor, PolicyConfig
from computeflow.generation import GenerationSettings


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class ResearchTask(Strict):
    id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,80}$")
    split: Literal["train", "calibration", "pilot", "test"]
    family: Literal["extraction", "math"]
    prompt: str = Field(min_length=1, max_length=100_000)
    expected_format: Literal["text", "json"]
    mock_scenario: Literal["success", "format_failure", "truncation"] = "success"


class DatasetManifest(Strict):
    version: Literal["research-dataset-v1"] = "research-dataset-v1"
    synthetic: bool
    source: str = Field(min_length=1)
    source_revision: str = Field(min_length=1)
    license: str = Field(min_length=1)
    public_file: str
    public_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    labels_file: str
    labels_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


class BudgetArm(Strict):
    id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,40}$")
    constraints: ComputeBudget

    @model_validator(mode="after")
    def capped(self):
        if self.constraints.max_cost_usd is None:
            raise ValueError("Research arms require finite per-request cost caps")
        return self


class SpendAuthorization(Strict):
    version: Literal["research-spend-authorization-v1"] = "research-spend-authorization-v1"
    authorizer: str = Field(min_length=1)
    approved_on: str = Field(min_length=1)
    scope: str = Field(min_length=1)
    max_cost_usd: Decimal = Field(ge=0, allow_inf_nan=False)


SYSTEMS = (
    "always-small-v0", "always-medium-v0", "always-large-v0", "static-router-v0",
    "cascade-v0", "model-only-v0", "computeflow-v0", "research-full",
    "research-no-replanning", "research-fixed-tokens", "research-no-verification",
    "research-always-verification", "research-no-uncertainty",
)


class ResearchProtocol(Strict):
    version: Literal["computeflow-research-v1"] = "computeflow-research-v1"
    name: str = Field(min_length=1, max_length=100)
    study_phase: Literal["development", "confirmatory"] = "confirmatory"
    dataset_manifest: str
    development_dataset_sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    execution_mode: Literal["mock", "live"] = "mock"
    model_snapshot: list[ModelDescriptor] = Field(min_length=1, max_length=30)
    generation: GenerationSettings = Field(default_factory=GenerationSettings)
    output_allowances: list[int] = Field(min_length=1, max_length=8)
    systems: list[str] = Field(default_factory=lambda: list(SYSTEMS))
    system_output_allowances: dict[str, int] = Field(default_factory=dict)
    system_policies: dict[str, PolicyConfig] = Field(default_factory=dict)
    budgets: list[BudgetArm] = Field(min_length=1, max_length=8)
    repeats: int = Field(default=1, ge=1, le=10)
    seed: int = 42
    global_max_cost_usd: Decimal
    development_spend_authorized: bool = False
    authorization_record: str | None = None
    quality_cost_weight_per_usd: float = Field(default=1.0, ge=0)
    quality_token_weight_per_1k: float = Field(default=0.0, ge=0)
    minimum_quality_gain: float = Field(default=0.01, ge=0, le=1)
    quality_target: float = Field(default=0.9, ge=0, le=1)
    minimum_cell_tasks: int = Field(default=20, ge=1)
    minimum_test_tasks: int = Field(default=100, ge=2)
    bootstrap_samples: int = Field(default=2000, ge=200, le=100_000)
    primary_comparator: str = "model-only-v0"
    quality_equivalence_margin: float | None = Field(default=None, ge=0, lt=1)
    power_decision: str | None = None
    closest_method_review_complete: bool = False
    baseline_adaptations: dict[str, str] = Field(default_factory=dict)
    official_model_snapshots_verified: bool = False
    frozen: bool = False

    @model_validator(mode="after")
    def coherent(self):
        if not self.global_max_cost_usd.is_finite() or self.global_max_cost_usd < 0:
            raise ValueError("Research spend cap must be finite and nonnegative")
        for values in (self.systems, self.output_allowances, [b.id for b in self.budgets]):
            if len(set(values)) != len(values):
                raise ValueError("Research arms, systems and allowances must be unique")
        if any(n < 1 or n > 32768 for n in self.output_allowances):
            raise ValueError("Output allowances must be between 1 and 32768")
        if not self.systems or any(s not in SYSTEMS for s in self.systems):
            raise ValueError("Unknown or empty research system list")
        if set(self.system_output_allowances) - set(self.systems) or any(
            allowance not in self.output_allowances
            for allowance in self.system_output_allowances.values()
        ):
            raise ValueError("System-specific output allowances must be declared study actions")
        if any(system.startswith("research-") for system in self.system_output_allowances):
            raise ValueError("Calibrated research systems select their allowance adaptively")
        if set(self.system_policies) - set(self.systems) or any(
                system.startswith("research-") for system in self.system_policies):
            raise ValueError("Baseline policy overrides must name declared non-research systems")
        if self.primary_comparator not in self.systems:
            raise ValueError("Primary comparator must be a configured system")
        if self.primary_comparator == "research-full":
            raise ValueError("Primary comparator must differ from research-full")
        if len({m.id for m in self.model_snapshot}) != len(self.model_snapshot):
            raise ValueError("Model snapshot IDs must be unique")
        if any(m.synthetic != (self.execution_mode == "mock") for m in self.model_snapshot):
            raise ValueError("Synthetic and live model pools cannot be mixed")
        if self.execution_mode == "live":
            if not self.development_spend_authorized or not self.authorization_record:
                raise ValueError("Live research requires a recorded authorization and total spend cap")
            if any(b.constraints.accounting_mode != "best_effort" for b in self.budgets):
                raise ValueError("Current live adapters require best-effort accounting")
        if self.frozen and self.execution_mode == "live" and self.study_phase == "confirmatory" and (
            self.quality_equivalence_margin is None or not self.power_decision
            or not self.closest_method_review_complete or not self.baseline_adaptations
            or not self.official_model_snapshots_verified
        ):
            raise ValueError("Live freeze needs pilot margin/power, closest methods and sourced snapshots")
        return self
