"""CF-072 offline regression fixtures, never exported as research training data."""

import copy
import csv
import io
import json
import tarfile
from pathlib import Path

import pytest

from computeflow.research.brain_dataset import (
    PIPELINE_VERSION,
    convert_row_to_bard_sr_training_pair,
    extract_empirical_outcomes_from_row,
    file_sha256,
    fit_brain_artifact_from_records,
    grouped_partitions,
    import_opensource_datasets,
    import_source_manifest,
    load_records_from_local_file,
    normalize_record,
    prepare_imported_dataset_for_training,
    prompt_hash,
    routing_examples,
    template_hash,
)
from scripts.train_local_brain import validate_dataset, validate_model_source

PROMPTS = [
    "Sort a list using merge sort.",
    "Translate this greeting into French.",
    "Summarize the deployment report.",
    "Calculate the area of a circle.",
    "Explain planetary orbits.",
    "Extract names as JSON.",
    "Find a path in a directed graph.",
    "Write a poem about winter.",
]


def source(**updates):
    return {
        "source_id": "unit-fixture",
        "dataset": "fixture",
        "objective": "routing",
        "payload_sha256": "a" * 64,
        "score_definition": "unit binary scorer",
        **updates,
    }


def observations():
    rows = []
    for i, prompt in enumerate(PROMPTS):
        for model, score, cost in (
            ("model-a@revision", True, 0.01),
            ("model-b@revision", False, 0.02),
        ):
            rows.append(
                normalize_record(
                    {
                        "task_id": str(i),
                        "split": "train",
                        "prompt": prompt,
                        "model_id": model,
                        "generation_settings": {"max_tokens": 512, "temperature": 0},
                        "correct": score,
                        "cost_usd": cost,
                    },
                    source(),
                )
            )
    return rows


def provenance():
    return {
        "version": PIPELINE_VERSION,
        "objective": "routing",
        "sources": [],
        "reserved_prompt_hashes": [],
        "reserved_template_hashes": [],
        "overlap_review": "Unit-test fixtures only; no research result.",
    }


def prepared(tmp_path):
    output = tmp_path / "prepared"
    prepare_imported_dataset_for_training(observations(), provenance(), output)
    return output


def test_measured_preferences_exclude_reference_and_unknown_fields():
    rows = observations()[:2]
    rows[0]["ground_truth"] = "SECRET_REFERENCE"
    rows[0]["rescue_gain"] = 0.9
    sft, dpo, skipped = routing_examples(rows)
    assert len(sft) == len(dpo) == 1
    assert not skipped
    encoded = json.dumps([sft, dpo])
    for forbidden in ("SECRET_REFERENCE", "rescue_gain", "correct", "cost_usd", "latency"):
        assert forbidden not in encoded
    assert json.loads(dpo[0]["chosen"][0]["content"])["model_id"] == "model-a@revision"
    assert "signed_gain_margin" not in dpo[0]


@pytest.mark.parametrize(
    "field,value",
    [
        ("correct", None),
        ("correct", "false"),
        ("correct", 0.7),
        ("cost_usd", float("nan")),
        ("cost_usd", -1),
    ],
)
def test_no_inferred_correctness_or_nonfinite_cost(field, value):
    row = {
        "task_id": "a",
        "split": "train",
        "prompt": "Request",
        "model_id": "exact-id",
        "generation_settings": {"max_tokens": 32},
        "correct": True,
    }
    row[field] = value
    if value is None:
        assert normalize_record(row, source())["correct"] is None
    else:
        with pytest.raises(ValueError):
            normalize_record(row, source())


def test_unknown_usage_remains_null_and_no_rescue_calibration():
    rows = observations()
    assert rows[0]["input_tokens"] is None
    assert rows[0]["latency_ms"] is None
    outcome = extract_empirical_outcomes_from_row(rows[0])[0]
    assert outcome["rescue_gain"] is outcome["harm"] is outcome["step_verified"] is None
    for function in (
        fit_brain_artifact_from_records,
        convert_row_to_bard_sr_training_pair,
        import_opensource_datasets,
    ):
        with pytest.raises(ValueError):
            function([])


def test_unknown_cost_and_tradeoffs_do_not_manufacture_preferences():
    rows = observations()[:2]
    rows[0]["cost_usd"] = None
    assert routing_examples(rows)[1] == []
    rows[0]["cost_usd"] = 0.03  # better quality, higher cost: incomparable
    assert routing_examples(rows)[1] == []
    rows[1]["correct"] = True
    rows[0]["cost_usd"] = None
    assert routing_examples(rows)[0] == []


def test_repeated_actions_fail_instead_of_choosing_favorable_run():
    rows = observations()[:2]
    with pytest.raises(ValueError, match="Repeated action"):
        routing_examples(rows + [rows[0]])


@pytest.mark.parametrize("suffix", [".json", ".jsonl", ".csv"])
@pytest.mark.parametrize(
    "split", [None, "test", "TEST", "validation", "train[:10]", "official_test"]
)
def test_split_boundary_all_builtin_formats(tmp_path, suffix, split):
    path = tmp_path / f"rows{suffix}"
    rows = [{"prompt": "Reserved", "split": split}]
    if suffix == ".json":
        path.write_text(json.dumps(rows))
    elif suffix == ".jsonl":
        path.write_text(json.dumps(rows[0]) + "\n")
    else:
        with path.open("w", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=["prompt", "split"])
            writer.writeheader()
            writer.writerows(rows)
    with pytest.raises(ValueError):
        load_records_from_local_file(path)


def test_groups_are_stable_and_templates_and_task_variants_never_cross_splits():
    rows = observations()
    extra = copy.deepcopy(rows[0])
    extra.update(task_id="another-id", dataset="another-dataset", model_id="other-model")
    extra["prompt"] = "  SORT A LIST using merge sort. "
    extra["prompt_hash"] = prompt_hash(extra["prompt"])
    extra["template_hash"] = template_hash(extra["prompt"])
    rows.append(extra)
    parts = grouped_partitions(rows)
    reverse = grouped_partitions(list(reversed(rows)))
    identity = lambda splits: {r["prompt_hash"]: split for split, rs in splits.items() for r in rs}
    assert identity(parts) == identity(reverse)
    assert len({r["group_id"] for rs in parts.values() for r in rs}) == len(PROMPTS)
    for split, rs in parts.items():
        for other, other_rows in parts.items():
            if split != other:
                assert {r["template_hash"] for r in rs}.isdisjoint(
                    {r["template_hash"] for r in other_rows}
                )
    with pytest.raises(ValueError, match="reserved"):
        grouped_partitions(rows, reserved_prompt_hashes=[rows[0]["prompt_hash"]])


def test_numeric_variants_link_across_datasets():
    rows = observations()
    for n in (12, 93):
        row = copy.deepcopy(rows[0])
        row.update(prompt=f"Count {n} apples", dataset=str(n), task_id=str(n))
        row["prompt_hash"], row["template_hash"] = (
            prompt_hash(row["prompt"]),
            template_hash(row["prompt"]),
        )
        rows.append(row)
    parts = grouped_partitions(rows)
    groups = {r["group_id"] for rs in parts.values() for r in rs if r["prompt"].startswith("Count")}
    assert len(groups) == 1


def test_prepared_exports_hashes_counts_and_no_overwrite(tmp_path):
    output = prepared(tmp_path)
    manifest = validate_dataset(output, run_dpo=True)
    assert all(s["sft_examples"] for s in manifest["splits"].values())
    assert not (output / "brain_artifact.json").exists()
    with pytest.raises(FileExistsError):
        prepare_imported_dataset_for_training(observations(), provenance(), output)
    (output / "sft_train.jsonl").write_text("tampered")
    with pytest.raises(ValueError, match="SHA-256"):
        validate_dataset(output)


def test_preflight_detects_overlap_even_if_file_hashes_are_updated(tmp_path):
    output = prepared(tmp_path)
    train = output / "sft_train.jsonl"
    dev = output / "sft_development.jsonl"
    dev.write_text(train.read_text().splitlines()[0] + "\n")
    file = output / "dataset_manifest.json"
    manifest = json.loads(file.read_text())
    manifest["files"][dev.name] = file_sha256(dev)
    manifest["splits"]["development"]["sft_examples"] = 1
    file.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="overlap"):
        validate_dataset(output)


def upstream_fixture():
    return {
        "dataset_name": "fixture",
        "model_name": "actual-model",
        "split": "train",
        "performance": 0.99,
        "cost": 9000,
        "records": [
            {
                "index": 0,
                "origin_query": "Original request",
                "prompt": "EXEMPLAR ANSWER",
                "ground_truth": "SECRET",
                "score": 0,
                "prediction": "wrong answer",
            }
        ],
    }


def write_manifest(tmp_path, payload, **updates):
    spec = {
        "source_id": "upstream-fixture",
        "dataset": "fixture",
        "split": "train",
        "origin": "https://example.org/unit-test-only",
        "revision": "a" * 40,
        "license": "unit-fixture-only",
        "license_review": "unit test, not a research source",
        "path": str(payload),
        "sha256": file_sha256(payload),
        "schema": "llmrouterbench",
        "model_id": "actual-model",
        "generation_settings": {"max_tokens": 512},
        "score_semantics": "binary_correctness",
        "score_definition": "Unit binary label",
        "settings_origin": "Unit fixture settings",
        "cost_currency": "USD",
        **updates,
    }
    path = tmp_path / "sources.json"
    path.write_text(
        json.dumps(
            {
                "version": PIPELINE_VERSION,
                "objective": "routing",
                "overlap_review": "unit fixtures only",
                "sources": [spec],
            }
        )
    )
    return path


def test_upstream_adapter_uses_records_original_query_and_nullable_usage(tmp_path):
    payload = tmp_path / "result.json"
    payload.write_text(json.dumps(upstream_fixture()))
    rows, receipt = import_source_manifest(write_manifest(tmp_path, payload))
    assert rows[0]["correct"] is False
    assert rows[0]["cost_usd"] is None
    assert rows[0]["prompt"] == "Original request"
    assert rows[0]["input_tokens"] is None
    assert "SECRET" not in json.dumps(rows)
    assert "EXEMPLAR" not in json.dumps(rows)
    assert receipt["sources"][0]["sha256"] == file_sha256(payload)


@pytest.mark.parametrize(
    "change",
    [
        {"split": "test"},
        {"revision": "main"},
        {"license_review": ""},
        {"sha256": "0" * 64},
        {"score_semantics": "accuracy>=0.5"},
        {"generation_settings": {}},
        {"generation_settings": {"api_key": "secret"}},
    ],
)
def test_source_manifest_rejects_unverified_or_heldout_inputs(tmp_path, change):
    payload = tmp_path / "result.json"
    payload.write_text(json.dumps(upstream_fixture()))
    with pytest.raises(ValueError):
        import_source_manifest(write_manifest(tmp_path, payload, **change))


def test_archive_member_reading_never_extracts_paths_or_links(tmp_path):
    import hashlib

    payload = tmp_path / "bench-release.tar.gz"
    raw = json.dumps(upstream_fixture()).encode()
    member = "results/bench/fixture/train/actual-model/result.json"
    with tarfile.open(payload, "w:gz") as archive:
        info = tarfile.TarInfo(member)
        info.size = len(raw)
        archive.addfile(info, io.BytesIO(raw))
    path = write_manifest(
        tmp_path, payload, member=member, member_sha256=hashlib.sha256(raw).hexdigest()
    )
    rows, _ = import_source_manifest(path)
    assert len(rows) == 1
    assert not (tmp_path / "results").exists()
    path = write_manifest(tmp_path, payload, member="../escape.json", member_sha256="a" * 64)
    with pytest.raises(ValueError, match="Unsafe"):
        import_source_manifest(path)


def test_decomposition_preserves_long_graph_and_rejects_bad_edges():
    nodes = [
        {
            "node_id": f"node-{i}",
            "sub_prompt": f"Do operation {i}",
            "depends_on": [] if i == 0 else [f"node-{i - 1}"],
        }
        for i in range(7)
    ]
    row = normalize_record(
        {"task_id": "graph", "prompt": "A complex workflow", "split": "train", "subtasks": nodes},
        source(objective="decomposition"),
    )
    assert row["subtasks"] == nodes
    nodes[0]["depends_on"] = ["missing"]
    with pytest.raises(ValueError, match="DAG"):
        normalize_record(
            {"task_id": "graph", "prompt": "Request", "split": "train", "subtasks": nodes},
            source(objective="decomposition"),
        )


def test_preflight_requires_preferences_only_when_dpo_requested(tmp_path):
    rows = observations()
    for row in rows:
        row["cost_usd"] = None
    output = tmp_path / "sft-only"
    prepare_imported_dataset_for_training(rows, provenance(), output)
    validate_dataset(output)
    with pytest.raises(ValueError, match="DPO requested"):
        validate_dataset(output, run_dpo=True)


def test_model_source_requires_immutable_revision(tmp_path):
    path = tmp_path / "model-source.json"
    path.write_text(
        json.dumps(
            {
                "model_id": "example/model",
                "revision": "main",
                "origin": "https://example.org",
                "license": "example",
                "verified_date": "2026-11-09",
                "selection_rationale": "unit fixture",
            }
        )
    )
    with pytest.raises(ValueError, match="commit"):
        validate_model_source(path)


def test_csv_typed_schema_and_exact_token_counts(tmp_path):
    path = tmp_path / "typed.csv"
    row = {
        "task_id": "fixture",
        "split": "train",
        "prompt": "Original public prompt",
        "model_id": "actual-model",
        "generation_settings": '{"max_tokens": 128}',
        "correct": "false",
        "input_tokens": "12",
        "output_tokens": "",
        "cost_usd": "0.02",
    }
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(row))
        writer.writeheader()
        writer.writerow(row)
    normalized = normalize_record(load_records_from_local_file(path)[0], source())
    assert normalized["correct"] is False
    assert normalized["input_tokens"] == 12
    assert normalized["output_tokens"] is None
    assert normalized["cost_usd"] == 0.02
    for invalid in (True, -1, 12.5, "12"):
        with pytest.raises(ValueError, match="usage"):
            normalize_record(
                {**load_records_from_local_file(path)[0], "input_tokens": invalid}, source()
            )


def test_output_caps_must_be_observed_and_unambiguous():
    row = {"task_id": "a", "split": "train", "prompt": "Request", "model_id": "exact-id"}
    for settings in (
        {"temperature": 0},
        {"max_tokens": 10, "max_output_tokens": 10},
        {"max_tokens": 0},
        {"max_tokens": True},
    ):
        with pytest.raises(ValueError):
            normalize_record({**row, "generation_settings": settings}, source())


def trained_fixture(tmp_path, objective="decomposition"):
    root = tmp_path / "trained"
    root.mkdir()
    adapter = root / "sft_lora_adapter"
    adapter.mkdir()
    config = adapter / "adapter_config.json"
    weights = adapter / "adapter_model.safetensors"
    config.write_text("{}")
    weights.write_bytes(b"unit-test-placeholder-not-real-weights")
    receipt = {
        "status": "completed",
        "objective": objective,
        "adapter_dir": adapter.name,
        "model_source": {"model_id": "reviewed/base", "revision": "a" * 40},
        "artifact_hashes": {str(p.relative_to(root)): file_sha256(p) for p in (config, weights)},
    }
    (root / "training_receipt.json").write_text(json.dumps(receipt))
    return root


def test_runtime_rejects_routing_adapter_as_decomposer_and_bad_hashes(tmp_path):
    from computeflow.local_brain import LocalRoutingBrainModel

    root = trained_fixture(tmp_path, objective="routing")
    with pytest.raises(ValueError, match="routing selector"):
        LocalRoutingBrainModel.from_pretrained(str(root))
    (root / "sft_lora_adapter/adapter_config.json").write_text("changed")
    with pytest.raises(ValueError, match="SHA-256"):
        LocalRoutingBrainModel.from_pretrained(str(root))


def test_runtime_loads_decomposition_with_exact_source_and_matching_prompt(tmp_path, monkeypatch):
    import computeflow.local_brain as brain
    from computeflow.research.brain_dataset import DECOMPOSITION_SYSTEM_PROMPT

    root = trained_fixture(tmp_path)
    observed = {}

    def loader(base, **kwargs):
        observed.update(base=base, **kwargs)
        return lambda prompt: []

    monkeypatch.setattr(brain, "make_hf_slm_decomposer", loader)
    model = brain.LocalRoutingBrainModel.from_pretrained(str(root))
    assert model.brain_artifact is None
    assert observed["base"] == "reviewed/base"
    assert observed["revision"] == "a" * 40
    assert observed["json_request"] is True
    assert observed["system_prompt"] == DECOMPOSITION_SYSTEM_PROMPT
    with pytest.raises(ValueError, match="Base model"):
        brain.LocalRoutingBrainModel.from_pretrained(str(root), base_model="wrong/base")
    with pytest.raises(ValueError, match="Ollama"):
        brain.LocalRoutingBrainModel.from_pretrained(str(root), use_ollama=True)


def test_decomposition_runtime_preserves_branching_edges():
    from computeflow.local_brain import decompose_prompt_to_subtasks

    graph = [
        {"node_id": "a", "sub_prompt": "Write Python code", "depends_on": []},
        {"node_id": "b", "sub_prompt": "Translate the note", "depends_on": []},
        {"node_id": "c", "sub_prompt": "Summarize results", "depends_on": ["a", "b"]},
    ]
    nodes, mode = decompose_prompt_to_subtasks("Request", local_slm_fn=lambda _: graph)
    assert mode == "local_slm"
    assert [n.depends_on for n in nodes] == [[], [], ["subtask_1", "subtask_2"]]
    graph[0]["depends_on"] = ["c"]
    _, mode = decompose_prompt_to_subtasks("Request", local_slm_fn=lambda _: graph)
    assert mode == "rule_fallback"


def test_slm_parser_preserves_arrays_instead_of_stripping_outer_brackets():
    from computeflow.local_brain import _parse_slm_subtasks

    expected = [{"sub_prompt": "First"}, {"sub_prompt": "Second"}]
    for value in (expected, {"subtasks": expected}):
        assert _parse_slm_subtasks(json.dumps(value)) == expected
        assert _parse_slm_subtasks("```json\n" + json.dumps(value) + "\n```") == expected
    with pytest.raises(ValueError):
        _parse_slm_subtasks('{"subtasks": "not a list"}')


def test_preferences_require_same_scorer_and_usd_mapping_is_explicit(tmp_path):
    rows = observations()[:2]
    rows[1]["score_definition"] = "a different scorer"
    with pytest.raises(ValueError, match="scorers"):
        routing_examples(rows)
    payload = tmp_path / "result.json"
    value = upstream_fixture()
    value["records"][0]["cost"] = 1.5
    payload.write_text(json.dumps(value))
    rows, _ = import_source_manifest(write_manifest(tmp_path, payload, cost_currency=None))
    assert rows[0]["cost_usd"] is None
    rows, _ = import_source_manifest(write_manifest(tmp_path, payload, cost_currency="USD"))
    assert rows[0]["cost_usd"] == 1.5


def test_multi_member_archive_is_scanned_once(tmp_path, monkeypatch):
    import hashlib

    import computeflow.research.brain_dataset as pipeline

    payload = tmp_path / "bench-release.tar.gz"
    members = ["bench/first.json", "bench/second.json"]
    contents = []
    with tarfile.open(payload, "w:gz") as archive:
        for index, name in enumerate(members):
            value = upstream_fixture()
            value["records"][0]["index"] = index
            value["records"][0]["origin_query"] = PROMPTS[index]
            raw = json.dumps(value).encode()
            contents.append(raw)
            info = tarfile.TarInfo(name)
            info.size = len(raw)
            archive.addfile(info, io.BytesIO(raw))
    path = write_manifest(
        tmp_path, payload, member=members[0], member_sha256=hashlib.sha256(contents[0]).hexdigest()
    )
    manifest = json.loads(path.read_text())
    second = dict(
        manifest["sources"][0],
        source_id="second-member",
        member=members[1],
        member_sha256=hashlib.sha256(contents[1]).hexdigest(),
    )
    manifest["sources"].append(second)
    path.write_text(json.dumps(manifest))
    opens = []
    original = pipeline.tarfile.open

    def counted(*args, **kwargs):
        opens.append(args[0])
        return original(*args, **kwargs)

    monkeypatch.setattr(pipeline.tarfile, "open", counted)
    rows, _ = import_source_manifest(path)
    assert len(rows) == 2
    assert opens == [payload]


def test_long_training_examples_fail_before_silent_label_truncation(monkeypatch):
    from scripts import train_local_brain as pipeline

    class Tokenizer:
        chat_template = "unit template"

        def apply_chat_template(self, *args, **kwargs):
            return list(range(100))

    monkeypatch.setattr(pipeline, "_rows", lambda _: [{"messages": []}])
    with pytest.raises(ValueError, match="max_length"):
        pipeline.check_sequence_lengths(Tokenizer(), Path("unit-memory-fixture"), 64, False)


def test_historical_model_only_scope_preserves_unknown_caps_without_dpo():
    from computeflow.research.brain_dataset import action_identity

    rows = observations()[:2]
    for row in rows:
        row.update(action_scope="historical_model_only", generation_settings=None)
    action = action_identity(rows[0])
    assert action["generation_settings"] is None
    assert action["action_scope"] == "historical_model_only"
    sft, dpo, _ = routing_examples(rows)
    assert len(sft) == 1
    assert dpo == []  # Even known costs do not enable preferences in this limited scope.
    with pytest.raises(ValueError, match="unknown settings"):
        action_identity({**rows[0], "generation_settings": {"max_tokens": 512}})
    with pytest.raises(ValueError, match="generation_settings"):
        action_identity({"model_id": "historical", "generation_settings": None})
