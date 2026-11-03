"""Fresh NVIDIA development, followed by independently sampled paired policy runs.

No official-test inference. Every inference uses the ordinary reservation runner.
Subcommands are deliberately separate: prepare, collect, fit, evaluate, summarize.
"""
import asyncio
import json
import math
import random
import shutil
import statistics
import sys
from pathlib import Path
from statistics import NormalDist

from computeflow.contracts import PolicyConfig
from computeflow.planner import profile
from computeflow.registry import catalog
from computeflow.research.contracts import ResearchProtocol, SpendAuthorization
from computeflow.research.data import digest, file_hash
from computeflow.research.panel import collect
from computeflow.research.runner import fit_study, provenance, verify_bundle, write_json
from computeflow.storage import Store

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / "experiments/runs/nvidia-development-v6"
DATA = ROOT / "experiments/datasets/gsm8k-v2/prepared"
DB = "sqlite:///" + str(ROOT / "computeflow.db")
SEED = 20261015
GENERATION = {"temperature": 1.0, "top_p": 0.95, "enable_thinking": False,
              "http_timeout_seconds": 120, "stop_on_provider_error": True}


def dataset(directory, tasks, labels):
    directory.mkdir(mode=0o700, parents=True)
    write_json(directory / "public.json", tasks)
    write_json(directory / "labels.private.json", {t["id"]: labels[t["id"]] for t in tasks})
    manifest = json.loads((DATA / "dataset.json").read_text())
    manifest.update(public_sha256=file_hash(directory / "public.json"),
                    labels_sha256=file_hash(directory / "labels.private.json"))
    write_json(directory / "dataset.json", manifest)


def prepare():
    if RUN.exists():
        raise ValueError("Preserve existing v6; no overwrite or uncertain redispatch")
    store = Store(DB)
    pool = json.loads((ROOT / "docs/models/NVIDIA_STUDY_POOL_v2.json").read_text())
    wanted = {"nvidia/nemotron-3.5-lightning-30b-a3b", "nvidia/nemotron-3-super-120b-a12b"}
    models = sorted((m for m in catalog(store, "live")
                     if m.provider == pool["public_connection"]["id"] and m.provider_model_id in wanted),
                    key=lambda m: m.id)
    store.engine.dispose()
    if {m.provider_model_id for m in models} != wanted or any(
            m.input_micro_usd_per_1k or m.output_micro_usd_per_1k for m in models):
        raise ValueError("Two exact configured NVIDIA models and zero trial rates required")
    used = set()
    for path in (ROOT / "experiments/runs").glob("**/public.json"):
        rows = json.loads(path.read_text())
        used.update(r["id"] for r in rows)
    source = json.loads((DATA / "public.json").read_text())
    candidates = [r for r in source if r["split"] == "train" and r["id"] not in used]
    bins = {"easy": [], "medium": []}
    for row in candidates:
        value = profile(row["prompt"]).difficulty
        if value >= 0.7:
            raise ValueError("Unexpected hard stratum: redesign calibration before collection")
        bins["easy" if value < 0.3 else "medium"].append(row)
    rng = random.Random(SEED)
    fitted_tasks = []
    for split in ("train", "calibration"):
        for bucket, n in (("easy", 30), ("medium", 10)):
            rng.shuffle(bins[bucket])
            chosen, bins[bucket] = bins[bucket][:n], bins[bucket][n:]
            if len(chosen) != n:
                raise ValueError("Not enough previously unallocated calibration tasks")
            fitted_tasks.extend({**r, "split": split} for r in chosen)
    # Simple random development-policy sample; not the old 80/20 difficulty quota.
    remaining = bins["easy"] + bins["medium"]
    rng.shuffle(remaining)
    held_out = [{**r, "split": "test"} for r in remaining[:100]]
    all_ids = [r["id"] for r in fitted_tasks + held_out]
    if len(all_ids) != 180 or len(set(all_ids)) != 180 or set(all_ids) & used:
        raise ValueError("Invalid development allocation")
    if any(not key.startswith("gsm8k-train-") for key in all_ids):
        raise ValueError("Official-test tasks may not enter development")
    threshold = statistics.median(profile(r["prompt"]).difficulty
                                  for r in fitted_tasks if r["split"] == "train")
    labels = json.loads((DATA / "labels.private.json").read_text())
    RUN.mkdir(mode=0o700, parents=True)
    write_json(RUN / "authorization.json", SpendAuthorization(
        authorizer="Md Jubayer Islam", approved_on="2026-10-15", max_cost_usd="0",
        scope="NVIDIA only; owner confirmed free quota and no paid charges in this conversation. Zero USD. No OpenAI/Groq.").model_dump(mode="json"))
    dataset(RUN / "development/0", fitted_tasks, labels)
    dataset(RUN / "heldout-development", held_out, labels)
    protocol = ResearchProtocol(name="NVIDIA v6 independent train and calibration",
        study_phase="development", dataset_manifest="dataset.json", execution_mode="live",
        model_snapshot=models, generation=GENERATION, output_allowances=[512, 2048],
        systems=["model-only-v0"], budgets=[{"id": "free", "constraints": {
            "max_cost_usd": "0", "max_latency_ms": 150000, "max_total_tokens": 8192,
            "max_model_calls": 1, "max_tool_calls": 0, "max_verification_calls": 0,
            "accounting_mode": "best_effort"}}], global_max_cost_usd="0",
        development_spend_authorized=True, authorization_record="../../authorization.json",
        quality_cost_weight_per_usd=0, quality_token_weight_per_1k=0.1, minimum_cell_tasks=10)
    write_json(RUN / "development/0/protocol.json", protocol.model_dump(mode="json"))
    write_json(RUN / "allocation.json", {
        "date": "2026-10-15", "seed": SEED, "source_revision": json.loads((DATA / "dataset.json").read_text())["source_revision"],
        "train": sorted(r["id"] for r in fitted_tasks if r["split"] == "train"),
        "calibration": sorted(r["id"] for r in fitted_tasks if r["split"] == "calibration"),
        "heldout_development": sorted(r["id"] for r in held_out),
        "static_large_threshold": threshold, "static_threshold_rule": "median training prompt difficulty, no outcome use",
        "development_evaluation_rule": "100 source-train tasks sampled without replacement from remaining unallocated training pool",
        "paired_variability_rule": "Fresh independent policy calls; never reuse shared panel draws for discordance or power",
        "official_test_calls": 0})
    write_json(RUN / "study.json", {"version": "nvidia-development-v6", "date": "2026-10-15",
        "workers": 1, "minimum_start_interval_seconds": 4, "http_timeout_seconds": 120,
        "source_sha256": provenance()["source_sha256"], "train_calibration_calls": 320,
        "development_policy_tasks": 100, "development_policy_systems": 2,
        "maximum_policy_calls": 400, "cash_cap_usd": "0", "generation": GENERATION,
        "notice": "All tasks from original GSM8K train. No confirmatory evidence or official-test dispatch."})
    print(json.dumps({"prepared": str(RUN), "collection_calls": 320,
                      "paired_development_tasks": 100, "static_threshold": threshold}))


def fit():
    directory = RUN / "development/0/collection"
    receipt = fit_study(directory, RUN / "quality.json")
    protocol = ResearchProtocol.model_validate_json((directory / "protocol.json").read_text())
    allocation = json.loads((RUN / "allocation.json").read_text())
    evaluation_root = RUN / "policy-evaluation"
    target = evaluation_root / "development/0"
    target.mkdir(mode=0o700, parents=True)
    for name in ("public.json", "labels.private.json", "dataset.json"):
        shutil.copy2(RUN / "heldout-development" / name, target / name)
    shutil.copy2(RUN / "authorization.json", evaluation_root / "authorization.json")
    shutil.copy2(RUN / "quality.json", evaluation_root / "quality.json")
    protocol = protocol.model_copy(update={
        "name": "NVIDIA v6 independently sampled heldout development policy evaluation",
        "frozen": True, "development_dataset_sha256": file_hash(RUN / "development/0/dataset.json"),
        "systems": ["research-full", "static-router-v0"], "primary_comparator": "static-router-v0",
        "system_output_allowances": {"static-router-v0": 2048},
        "system_policies": {"static-router-v0": PolicyConfig(name="Development static feature router",
            routing_mode="static", small_threshold=0, large_threshold=allocation["static_large_threshold"],
            adaptive_tokens=False, verification_enabled=False)},
        "budgets": [protocol.budgets[0].model_copy(update={"constraints":
            protocol.budgets[0].constraints.model_copy(update={"max_model_calls": 2,
                                                               "max_latency_ms": 300000})})]})
    protocol = ResearchProtocol.model_validate(protocol.model_dump())
    write_json(target / "protocol.json", protocol.model_dump(mode="json"))
    spec = json.loads((RUN / "study.json").read_text())
    spec.update(protocol_sha256=file_hash(target / "protocol.json"),
                quality_sha256=receipt["artifact_sha256"], stage="development-policy-evaluation")
    write_json(evaluation_root / "study.json", spec)
    print(json.dumps({"fit": receipt, "evaluation_protocol": str(target / "protocol.json"),
                      "notice": "Development selection lock only; not a confirmatory freeze"}))


def summarize():
    directory = RUN / "policy-evaluation/development/0/collection"
    verify_bundle(directory)
    manifest = json.loads((directory / "manifest.json").read_text())
    rows = json.loads((directory / "observations.json").read_text())
    ids = set(json.loads((RUN / "allocation.json").read_text())["heldout_development"])
    expected = {(key, system) for key in ids for system in ("research-full", "static-router-v0")}
    if manifest["status"] != "completed" or manifest["unresolved_admissions"] or len(rows) != 200 or {
            (r["task_id"], r["system"]) for r in rows} != expected:
        raise ValueError("Power requires the complete independent paired development grid")
    if any(r["result"]["usage"] is None or r["result"]["violations"] for r in rows):
        raise ValueError("Unknown usage or reservation violations block the development gate")
    by_task = {key: {r["system"]: r for r in rows if r["task_id"] == key} for key in sorted(ids)}
    differences = [arms["research-full"]["score"] - arms["static-router-v0"]["score"]
                   for arms in by_task.values()]
    discordant, n = sum(d != 0 for d in differences), len(differences)
    z = NormalDist().inv_cdf(0.95)
    p = discordant / n
    q_upper = (p + z*z/(2*n) + z*math.sqrt(p*(1-p)/n + z*z/(4*n*n))) / (1+z*z/n)
    required = math.ceil((NormalDist().inv_cdf(.975) + NormalDist().inv_cdf(.90))**2 * q_upper / .05**2)
    report = {"date": "2026-10-15", "study_phase": "development", "independent_tasks": n,
        "independently_sampled_policy_calls": True, "paired_score_delta": statistics.mean(differences),
        "paired_score_sample_variance": statistics.variance(differences),
        "discordant_tasks": discordant, "discordance": p, "discordance_upper_one_sided_95_wilson": q_upper,
        "provisional_margin": .05, "one_sided_alpha": .025, "power_target": .90,
        "planning_assumption": "true paired quality difference zero; normal matched-binary approximation, independent methods review pending",
        "required_tasks_approximation": required, "gsm8k_1319_meets_approximation": required <= 1319,
        "second_benchmark_required": required > 1319, "confirmatory_frozen": False,
        "official_test_calls": 0, "rows_sha256": digest(rows), "systems": {}}
    for system in ("research-full", "static-router-v0"):
        group = [r for r in rows if r["system"] == system]
        report["systems"][system] = {"tasks": len(group), "success": statistics.mean(r["score"] for r in group),
            "provider_tokens": sum(r["result"]["usage"]["input_tokens"] + r["result"]["usage"]["output_tokens"] for r in group),
            "model_calls": sum(r["result"]["budget"]["model_calls"] for r in group),
            "unknown_usage": 0, "failures": sum(r["result"]["status"] != "completed" for r in group),
            "mean_controller_ms": statistics.mean(r["controller_ms"] for r in group)}
    write_json(RUN / "DEVELOPMENT_RESULTS.json", report)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) == 2 else ""
    if command == "prepare":
        prepare()
    elif command == "collect":
        print(json.dumps(asyncio.run(collect(RUN, "development", DB))))
    elif command == "fit":
        fit()
    elif command == "evaluate":
        print(json.dumps(asyncio.run(collect(RUN / "policy-evaluation", "development", DB, "evaluate"))))
    elif command == "summarize":
        summarize()
    else:
        raise SystemExit(__doc__)
