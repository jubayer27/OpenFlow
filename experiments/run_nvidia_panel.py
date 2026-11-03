"""Prepare or collect the frozen, NVIDIA-only development response panel.

Usage: PYTHONPATH=. .venv/bin/python experiments/run_nvidia_panel.py prepare|collect
No OpenAI/Groq calls. Collection stops on provider errors/unknown usage.
"""
import asyncio
import json
import random
import sys
from pathlib import Path

from computeflow.planner import profile
from computeflow.registry import catalog
from computeflow.research.contracts import ResearchProtocol, SpendAuthorization
from computeflow.research.data import file_hash
from computeflow.research.panel import collect
from computeflow.research.runner import provenance, write_json
from computeflow.storage import Store

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / "experiments/runs/nvidia-panel-study-v1"
DATA = ROOT / "experiments/datasets/gsm8k-v2/prepared"
DB = "sqlite:///" + str(ROOT / "computeflow.db")


def prepare():
    if RUN.exists():
        raise RuntimeError(f"Preserve existing run at {RUN}; do not overwrite")
    RUN.mkdir(parents=True, mode=0o700)
    store = Store(DB)
    pool_id = json.loads((ROOT / "docs/models/NVIDIA_STUDY_POOL_v2.json").read_text())[
        "public_connection"]["id"]
    models = [m for m in catalog(store, "live") if m.provider == pool_id]
    if len(models) != 3 or any(m.input_micro_usd_per_1k or m.output_micro_usd_per_1k for m in models):
        raise RuntimeError("The configured NVIDIA study pool/zero trial cash prices changed")
    all_tasks = json.loads((DATA / "public.json").read_text())
    labels = json.loads((DATA / "labels.private.json").read_text())
    prior = json.loads((ROOT / "experiments/runs/pilot-plan-2026-10-13/public.json").read_text())
    excluded = {t["id"] for t in prior}
    candidates = [t for t in all_tasks if t["split"] == "pilot" and t["id"] not in excluded]
    bins = {"easy": [], "medium": [], "hard": []}
    for task in candidates:
        value = profile(task["prompt"]).difficulty
        bins["easy" if value < 0.3 else "medium" if value < 0.7 else "hard"].append(task)
    rng = random.Random(20261013)
    selected = {}
    for name, amount in (("train", {"easy": 30, "medium": 10}),
                         ("calibration", {"easy": 30, "medium": 10}),
                         ("pilot", {"easy": 80, "medium": 20})):
        selected[name] = []
        for difficulty, count in amount.items():
            rng.shuffle(bins[difficulty])
            take, bins[difficulty] = bins[difficulty][:count], bins[difficulty][count:]
            selected[name].extend([{**task, "split": name} for task in take])
        rng.shuffle(selected[name])
    if any(len(selected[s]) != n for s, n in (("train",40), ("calibration",40), ("pilot",100))):
        raise RuntimeError(f"Insufficient split support: { {k:len(v) for k,v in selected.items()} }")
    # Interleave the three disjoint splits evenly, so no worker has a different mix.
    shards = [[] for _ in range(3)]
    for split in ("train", "calibration", "pilot"):
        for index, task in enumerate(selected[split]):
            shards[index % len(shards)].append(task)
    authorization = SpendAuthorization(authorizer="Md Jubayer Islam", approved_on="2026-10-13",
        scope="NVIDIA advertised free trial endpoints only. No paid OpenAI or Groq calls; zero USD cash cap.",
        max_cost_usd="0")
    write_json(RUN / "authorization.json", authorization.model_dump(mode="json"))
    configs = []
    for index, tasks in enumerate(shards):
        directory = RUN / "development" / str(index)
        directory.mkdir(parents=True, mode=0o700)
        public = directory / "public.json"
        private = directory / "labels.private.json"
        write_json(public, tasks)
        write_json(private, {task["id"]: labels[task["id"]] for task in tasks})
        manifest = json.loads((DATA / "dataset.json").read_text())
        manifest.update(public_file=public.name, labels_file=private.name,
                        public_sha256=file_hash(public), labels_sha256=file_hash(private))
        write_json(directory / "dataset.json", manifest)
        protocol = ResearchProtocol(name=f"NVIDIA development panel shard {index}",
            dataset_manifest="dataset.json", execution_mode="live", model_snapshot=models,
            output_allowances=[512,2048], systems=["model-only-v0"],
            budgets=[{"id":"nvidia-free-trial", "constraints": {
                "max_cost_usd":"0", "max_latency_ms":60000, "max_total_tokens":8192,
                "max_model_calls":1, "accounting_mode":"best_effort"}}],
            global_max_cost_usd="0", development_spend_authorized=True,
            authorization_record="../../authorization.json", quality_cost_weight_per_usd=0,
            quality_token_weight_per_1k=.1, minimum_cell_tasks=10, frozen=False)
        path = directory / "protocol.json"
        write_json(path, protocol.model_dump(mode="json"))
        configs.append(path)
    write_json(RUN / "study.json", {"version":"nvidia-panel-v1", "date":"2026-10-13",
        "seed":20261013,"workers":3,"minimum_start_interval_seconds":2.0,
        "stage_sizes":{"train":40,"calibration":40,"development_evaluation":100},
        "task_buckets":{"train":{"easy":30,"medium":10},
        "calibration":{"easy":30,"medium":10},"development_evaluation":{"easy":80,"medium":20}},
        "source_sha256":provenance()["source_sha256"], "model_ids":[m.id for m in models],
        "public_source_file_sha256":file_hash(DATA / "public.json"),
        "excludes_prior_pilot_task_ids":sorted(excluded),
        "protocol_sha256":[file_hash(p) for p in configs],
        "notice":"Exploratory development split from GSM8K source training pool; not official test or a powered confirmatory evaluation."})
    store.engine.dispose()
    print(json.dumps({"prepared":str(RUN),"workers":len(configs),"models":[m.id for m in models],
        "tasks":{s:len(v) for s,v in selected.items()},"calls":180*3*2,
        "cash_admission_usd":"0.00","retained_labels_private":True},indent=2))


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in {"prepare","collect"}:
        raise SystemExit(__doc__)
    if sys.argv[1] == "prepare":
        prepare()
    else:
        print(json.dumps(asyncio.run(collect(RUN, "development", DB)), indent=2), flush=True)
