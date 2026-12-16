import copy
import json

import pytest

from computeflow.research.tier_study import (
    assign_roles,
    features,
    identity_keys,
    input_only,
    load_role,
)


def row(name, *, domain="swebench", instance=None):
    return {
        "id": name,
        "benchmark": domain,
        "instance_id": instance or name,
        "messages": [{"role": "user", "content": "Solve the task named " + name}],
        "target_tier_id": 2,
        "target_tier": "high",
    }


def test_role_assignment_does_not_access_labels():
    class NoLabels(dict):
        def __getitem__(self, key):
            if key.startswith("target_"):
                raise AssertionError("Label access before role freeze")
            return super().__getitem__(key)

    rows = [NoLabels(row(name)) for name in ["alpha", "beta", "gamma", "delta", "epsilon", "zeta"]]
    roles = assign_roles(rows)
    assert {a["role"] for a in roles.values()} == {"train", "calibration", "development", "final"}
    assert roles == assign_roles(list(reversed(rows)))


def test_related_meeting_and_conversation_rows_share_identity():
    for domain, identities in [
        ("qmsum", ["ES2004a_gen_0", "ES2004a_spec_1"]),
        ("mtrag", ["conversation_turn_1", "conversation_turn_3"]),
        ("bfcl", ["live_multiple_100-42-4", "live_multiple_101-42-5"]),
    ]:
        left = identity_keys(row("left", domain=domain, instance=identities[0]))
        right = identity_keys(row("right", domain=domain, instance=identities[1]))
        assert left[1] == right[1]


def test_duplicate_or_number_template_requests_are_connected():
    first, second = row("alpha"), row("beta")
    first["messages"][0]["content"] = "Calculate 12 + 3"
    second["messages"][0]["content"] = "CALCULATE 24 + 8"
    assert identity_keys(first)[3] == identity_keys(second)[3]


def test_features_have_no_top_level_label_or_audit_input():
    first = row("alpha")
    second = copy.deepcopy(first)
    second.update(target_tier="low", target_tier_id=0, benchmark="fake-audit", collector="secret")
    assert features(input_only(first)) == features(input_only(second))
    changed = copy.deepcopy(first)
    changed["messages"].append({"role": "tool", "content": "A tail result that must be included"})
    assert features(input_only(first)) != features(input_only(changed))


def test_unknown_message_fields_and_final_role_are_rejected(tmp_path):
    bad = row("alpha")
    bad["messages"][0]["observed_success"] = True
    with pytest.raises(ValueError, match="Unsupported message"):
        input_only(bad)
    with pytest.raises(ValueError, match="Final role"):
        load_role(tmp_path, "final")


def test_changed_role_files_fail_hash_before_reading(tmp_path):
    (tmp_path / "manifest.json").write_text(json.dumps({"files": {"role_map.json": "bad"}}))
    (tmp_path / "role_map.json").write_text("{}")
    with pytest.raises(ValueError, match="Role map hash"):
        load_role(tmp_path, "train")


def test_structured_text_blocks_preserved_but_grouped_with_plain_text():
    plain = row("alpha")
    structured = copy.deepcopy(plain)
    structured["messages"][0]["content"] = [
        {"type": "text", "text": plain["messages"][0]["content"]}
    ]
    assert identity_keys(plain)[2:4] == identity_keys(structured)[2:4]
    assert isinstance(input_only(structured)["messages"][0]["content"], list)
