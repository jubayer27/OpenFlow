"""CF-068 offline acceptance for opt-in task-aware heuristic routing (synthetic only)."""

from computeflow.contracts import ComputeBudget, PolicyConfig
from computeflow.planner import plan, profile
from computeflow.registry import MODELS
from computeflow.task_router import CapabilityProfile, analyze, plan_task_aware, profile_v1

POLICY = PolicyConfig(name="task aware", routing_mode="task_aware")
BUDGET = ComputeBudget(max_cost_usd="1")


def route(prompt, **kwargs):
    return plan(profile_v1(prompt), BUDGET, MODELS, POLICY, **kwargs)


def test_families_and_complexity():
    assert analyze("hello there!").family == "chat"
    assert analyze("Summarize this article in three key points").family == "summarization"
    assert analyze("Translate this sentence in french").family == "translation"
    assert analyze("Extract the fields as JSON with this schema").family == "extraction"
    hard = analyze("Refactor this distributed Python service to fix a race condition across threads")
    easy = analyze("Write a quick one-line python function to add two numbers")
    assert hard.family == easy.family == "coding"
    assert hard.difficulty > easy.difficulty
    assert "systems_code" in hard.complexity_signals
    assert hard.output_token_estimate > easy.output_token_estimate


def test_routes_by_task_not_only_length():
    assert route("hi").model_id == "mock-small"
    assert route("Summarize the key points of this note").model_id in {"mock-small", "mock-medium"}
    assert route(
        "Prove rigorously that the derivative of x^2 is 2x and derive the complexity, step 1 then step 2"
    ).model_id == "mock-large"
    assert route("Refactor the entire codebase architecture to fix a concurrency memory leak").tier == "large"
    selected = route("hi")
    assert selected.selection_basis.endswith("_uncalibrated")
    assert "synthetic" in selected.selection_basis


def test_extraction_prefers_structured_output_support():
    chosen = route("Extract the name and date fields as JSON")
    assert chosen.model_id != "mock-small"  # mock-small structured_output is unknown


def test_image_generation_hard_requirement_abstains_with_reason():
    task = analyze("Generate an image of a red logo for my startup")
    assert task.family == "image_generation"
    assert plan_task_aware(task.to_profile(), BUDGET, MODELS, POLICY, analysis=task) is None
    override = {"mock-medium": CapabilityProfile(model_id="mock-medium", synthetic=True,
                                                 capabilities={"image_generation": "supported"})}
    chosen = plan_task_aware(task.to_profile(), BUDGET, MODELS, POLICY, analysis=task,
                             capability_overrides=override)
    assert chosen.model_id == "mock-medium"
    assert any(r["reason"] == "missing_capability_image_generation" for r in chosen.rejected_alternatives)


def test_budget_escalation_and_priorities_still_respected():
    tight = ComputeBudget(max_cost_usd="0.0005")
    chosen = plan(profile_v1("Prove the theorem rigorously"), tight, MODELS, POLICY)
    assert chosen is None or chosen.reserved_micro_usd <= 500
    escalated = route("hi", desired_tier="medium")
    assert escalated.tier == "medium"
    cheap = route("Prove the theorem rigorously", routing_priority="cost")
    assert cheap.model_id == "mock-small" and cheap.selection_basis.startswith("task_aware_filter")


def test_live_models_have_unknown_fit_and_default_profiler_unchanged():
    live = MODELS[1].model_copy(update={"synthetic": False, "id": "live-x"})
    chosen = plan(profile_v1("hello"), BUDGET, (live,), POLICY)
    assert "fit_unknown" in chosen.selection_basis
    assert profile("hello").profiler_version == "rules-v0"
    assert "prompt" not in analyze("secret text").model_dump_json()
