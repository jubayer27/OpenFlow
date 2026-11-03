"""Independent synthetic truth tables, leakage barriers and replay accounting."""

import inspect

import pytest
from pydantic import ValidationError

from computeflow.contracts import ComputeBudget, ModelDescriptor, PolicyConfig, TaskProfile, Usage
from computeflow.planner import plan
from computeflow.research.gain_replay import replay
from computeflow.research.paired_gain import (
    Action,
    GainArtifact,
    Observation,
    fit_gain,
    gain_key,
    select_gain,
)

MODELS = tuple(ModelDescriptor(id=name, provider="mock", tier="small", context_limit=1024,
               output_limit=128, input_micro_usd_per_1k=1, output_micro_usd_per_1k=1,
               price_snapshot_id="synthetic") for name in ("a", "b", "c"))
ACTIONS = [Action(model_id=m.id, allowance=64) for m in MODELS]
PROFILE = TaskProfile(family="math", difficulty=0.2, context_tokens=10, output_token_estimate=64)
POLICY = PolicyConfig(name="gain-test", quality_cost_weight_per_usd=0)


def panel(n=80, splits=("train", "calibration"), outcomes=(0, 1, 0)):
    return [Observation(task_id=f"{split}-{i}", group_id=f"{split}-{i}", split=split,
                        synthetic=True, profile=PROFILE, action=a, signal="stop",
                        score=outcomes[j], usage=Usage(input_tokens=10, output_tokens=40))
            for split in splits for i in range(n) for j, a in enumerate(ACTIONS)]


def fitted(rows=None, minimum=20):
    return fit_gain(rows or panel(), "a"*64, MODELS, ACTIONS, minimum=minimum)


def choose(artifact, **overrides):
    kwargs = {"previous": plan(PROFILE, ComputeBudget(), (MODELS[0],), output_allowance=64),
              "signal": "stop", "source_usage_known": True}
    kwargs.update(overrides)
    return select_gain(artifact, PROFILE, ComputeBudget(), MODELS, POLICY, **kwargs)


def test_signed_truth_table_and_harmful_continuation_stops():
    artifact = fitted()
    rescue = artifact.cells[gain_key(PROFILE, ACTIONS[0], "stop", ACTIONS[1])]
    reverse = artifact.cells[gain_key(PROFILE, ACTIONS[1], "stop", ACTIONS[0])]
    assert rescue.rescue > 0.99 and rescue.harm < 0.001
    assert rescue.gain_lower > 0 and reverse.gain_upper < 0
    assert choose(artifact).model_id == "b"
    source = plan(PROFILE, ComputeBudget(), (MODELS[1],), output_allowance=64)
    assert choose(artifact, previous=source) is None
    assert rescue.mean == pytest.approx(-reverse.mean)
    # Four equally frequent outcomes have rescue == harm and zero signed gain.
    rows = panel(4)
    truth = ((0, 0), (0, 1), (1, 0), (1, 1))
    for r in rows:
        r.score = truth[int(r.task_id.rsplit("-", 1)[1])][int(r.action.model_id == "b")]
    equal = fitted(rows, minimum=1).cells[gain_key(PROFILE, ACTIONS[0], "stop", ACTIONS[1])]
    assert equal.rescue == equal.harm == 0.25
    assert equal.mean == 0


def test_small_supported_cells_still_stop_under_wide_bounds():
    artifact = fitted(panel(2), minimum=1)
    assert choose(artifact) is None
    assert choose(artifact, use_bounds=False).model_id == "b"
    assert choose(fitted(panel(2), minimum=3), use_bounds=False) is None


@pytest.mark.parametrize("state", ["unknown", "error", "unseen", "no_calls", "no_tokens", "no_cost"])
def test_stop_states_and_budget_edges(state):
    artifact = fitted()
    initial = plan(PROFILE, ComputeBudget(), (MODELS[0],), output_allowance=64)
    kwargs = {"previous": initial, "signal": "stop", "source_usage_known": True}
    budget = ComputeBudget()
    if state == "unknown": kwargs["source_usage_known"] = False
    if state in ("error", "unseen"): kwargs["signal"] = state
    if state == "no_calls": budget.max_model_calls = 0
    if state == "no_tokens": budget.max_total_tokens = 73  # exact 64-token action needs 74
    if state == "no_cost": budget.max_cost_usd = 0
    assert select_gain(artifact, PROFILE, budget, MODELS, POLICY, **kwargs) is None


@pytest.mark.parametrize("kind", ["test", "replay", "duplicate", "missing", "split", "group", "profile", "mixed"])
def test_reject_invalid_fitting_evidence(kind):
    rows = panel(2)
    if kind in ("test", "replay"):
        value = rows[0].model_dump(); value["split"] = kind
        if kind == "test":
            with pytest.raises(ValidationError): Observation.model_validate(value)
            return
        rows[0] = Observation.model_validate(value)
    if kind == "duplicate": rows.append(rows[0])
    if kind == "missing": rows.pop()
    if kind == "split": rows[0].split = "calibration"
    if kind == "group": rows[3].group_id = rows[0].group_id
    if kind == "profile": rows[0].profile = PROFILE.model_copy(update={"difficulty": 0.9})
    if kind == "mixed": rows[0].synthetic = False
    with pytest.raises(ValueError): fitted(rows)


def test_artifact_canonical_roundtrip_and_no_raw_labels_or_ids():
    rows = panel()
    artifact = fitted(rows)
    assert fitted(list(reversed(rows))).sha256 == artifact.sha256
    assert GainArtifact.model_validate_json(artifact.model_dump_json()).sha256 == artifact.sha256
    serialized = artifact.model_dump_json()
    assert '"score"' not in serialized and 'train-0' not in serialized
    assert 'task_id' not in inspect.signature(select_gain).parameters
    changed = tuple(m.model_copy(update={"price_snapshot_id": "changed"}) for m in MODELS)
    with pytest.raises(ValueError, match="snapshot"):
        select_gain(artifact, PROFILE, ComputeBudget(), changed, POLICY,
                    previous=choose(artifact), signal="stop", source_usage_known=True)


def test_replay_is_matched_and_unknown_source_is_retained():
    fitting, rows = panel(), panel(3, ("replay",))
    artifact = fitted(fitting)
    # A timeout still has a scored failure, but its token use remains unknown.
    rows[0].usage = None
    rows[0].signal = "error"
    rows[0].final_visible = False
    report = replay(fitting, rows, artifact, MODELS, ACTIONS[0],
                    ComputeBudget(max_model_calls=2, max_total_tokens=200), POLICY)
    for arm in report["arms"].values():
        assert arm["tasks"] == 3
        assert arm["unknown_actions"] == 1
        assert arm["total_tokens"] is None
        assert arm["uncertain_reserved_tokens"] == 74
        assert arm["reservation_violations"] == 0
    bounded = report["arms"]["paired_bound"]
    assert bounded["escalations"] == bounded["rescues"] == bounded["successes"] == 2
    assert bounded["known_token_subtotal"] == 200
    assert report["paired_comparisons"]["paired_bound"]["token_difference_interval"] is None
    assert report["provider_calls"] == 0
    replayed = replay(fitting, rows, artifact, MODELS, ACTIONS[0],
                      ComputeBudget(max_model_calls=2, max_total_tokens=200), POLICY)
    report.pop("selection_ms"); replayed.pop("selection_ms")
    assert report == replayed


def test_replay_retains_reservation_on_unknown_destination_and_respects_call_limit():
    fitting, rows = panel(), panel(2, ("replay",))
    artifact = fitted(fitting)
    rows[1].usage = None
    for calls in (1, 2):
        report = replay(fitting, rows, artifact, MODELS, ACTIONS[0],
                        ComputeBudget(max_model_calls=calls), POLICY)
        result = report["arms"]["paired_bound"]
        assert result["escalations"] == (2 if calls == 2 else 0)
        assert result["unknown_actions"] == (1 if calls == 2 else 0)
        assert result["uncertain_reserved_tokens"] == (74 if calls == 2 else 0)
        if calls == 2:
            assert result["total_tokens"] is None
        else:
            assert result["total_tokens"] == 100


def test_replay_rejects_overlap_and_tampered_fit():
    fitting, rows = panel(), panel(2, ("replay",))
    artifact = fitted(fitting)
    for r in rows[:3]: r.group_id = "train-0"
    with pytest.raises(ValueError, match="overlaps"):
        replay(fitting, rows, artifact, MODELS, ACTIONS[0], ComputeBudget(), POLICY)
    rows = panel(2, ("replay",))
    artifact.cells[next(iter(artifact.cells))].rescue = 0
    with pytest.raises(ValueError, match="mismatch"):
        replay(fitting, rows, artifact, MODELS, ACTIONS[0], ComputeBudget(), POLICY)


def test_replay_decision_cannot_see_destination_correctness():
    fitting, rows = panel(), panel(2, ("replay",))
    artifact = fitted(fitting)
    before = replay(fitting, rows, artifact, MODELS, ACTIONS[0], ComputeBudget(max_model_calls=2), POLICY)
    for row in rows:
        if row.action.model_id != "a": row.score = 1-row.score
    after = replay(fitting, rows, artifact, MODELS, ACTIONS[0], ComputeBudget(max_model_calls=2), POLICY)
    assert before["arms"]["paired_bound"]["escalations"] == after["arms"]["paired_bound"]["escalations"]
    assert before["arms"]["paired_bound"]["successes"] != after["arms"]["paired_bound"]["successes"]


def test_mutated_nested_evidence_is_revalidated():
    rows = panel(2)
    rows[0].score = 2
    with pytest.raises(ValidationError):
        fitted(rows)
    rows = panel(2)
    rows[0].usage.input_tokens = -1
    with pytest.raises(ValidationError):
        fitted(rows)
