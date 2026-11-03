"""Prepare a fresh, NVIDIA-only development panel; never opens the official test split."""
import json
import random
from pathlib import Path

from computeflow.planner import profile
from computeflow.registry import catalog
from computeflow.research.contracts import ResearchProtocol, SpendAuthorization
from computeflow.research.data import file_hash
from computeflow.research.runner import provenance, write_json
from computeflow.storage import Store

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / "experiments/runs/nvidia-panel-v5"
DATA = ROOT / "experiments/datasets/gsm8k-v2/prepared"
DB = "sqlite:///" + str(ROOT / "computeflow.db")
SEED = 20261014


def prepare() -> dict:
    if RUN.exists():
        raise RuntimeError(f"Preserve existing run; refusing to overwrite {RUN}")
    store = Store(DB)
    pool = json.loads((ROOT / "docs/models/NVIDIA_STUDY_POOL_v2.json").read_text())
    provider_id = pool["public_connection"]["id"]
    wanted = {"nvidia/nemotron-3.5-lightning-30b-a3b", "nvidia/nemotron-3-super-120b-a12b"}
    models = [m for m in catalog(store, "live")
              if m.provider == provider_id and m.provider_model_id in wanted]
    if {m.provider_model_id for m in models} != wanted:
        raise RuntimeError("The two pinned NVIDIA models are not both configured/enabled")
    if any(m.input_micro_usd_per_1k != 0 or m.output_micro_usd_per_1k != 0 for m in models):
        raise RuntimeError("Configured NVIDIA trial cash rates changed; stop and review spend")
    models.sort(key=lambda m: m.provider_model_id)

    public_source = json.loads((DATA / "public.json").read_text())
    private_source = json.loads((DATA / "labels.private.json").read_text())
    used = set()
    for path in (ROOT / "experiments/runs").glob("**/public.json"):
        try:
            used.update(row["id"] for row in json.loads(path.read_text()))
        except (OSError, ValueError, TypeError, KeyError):
            continue
    candidates = [row for row in public_source
                  if row["split"] == "train" and row["id"] not in used]
    bins = {"easy": [], "medium": []}
    for row in candidates:
        difficulty = profile(row["prompt"]).difficulty
        bucket = "easy" if difficulty < 0.3 else "medium" if difficulty < 0.7 else None
        if bucket:
            bins[bucket].append(row)
    rng = random.Random(SEED)
    selected = {}
    for split, sizes in (("train", {"easy": 30, "medium": 10}),
                         ("calibration", {"easy": 30, "medium": 10}),
                         ("pilot", {"easy": 80, "medium": 20})):
        selected[split] = []
        for bucket, size in sizes.items():
            rng.shuffle(bins[bucket])
            chosen, bins[bucket] = bins[bucket][:size], bins[bucket][size:]
            selected[split].extend([{**row, "split": split} for row in chosen])
        rng.shuffle(selected[split])
    if [len(selected[key]) for key in ("train", "calibration", "pilot")] != [40, 40, 100]:
        raise RuntimeError("Fresh source tasks do not meet the prespecified development allocation")
    ids = [row["id"] for rows in selected.values() for row in rows]
    if len(ids) != len(set(ids)) or set(ids) & used:
        raise RuntimeError("Development tasks overlap a prior public experimental allocation")

    RUN.mkdir(mode=0o700, parents=True)
    authorization = SpendAuthorization(authorizer="Md Jubayer Islam", approved_on="2026-10-14",
        scope="NVIDIA advertised free trial endpoints only; zero paid inference, embedding, or rerun budget.",
        max_cost_usd="0")
    write_json(RUN / "authorization.json", authorization.model_dump(mode="json"))
    directory = RUN / "development" / "0"
    directory.mkdir(mode=0o700, parents=True)
    tasks = [row for split in ("train", "calibration", "pilot") for row in selected[split]]
    public_path = directory / "public.json"
    labels_path = directory / "labels.private.json"
    write_json(public_path, tasks)
    write_json(labels_path, {row["id"]: private_source[row["id"]] for row in tasks})
    manifest = json.loads((DATA / "dataset.json").read_text())
    manifest.update(public_file=public_path.name, labels_file=labels_path.name,
                    public_sha256=file_hash(public_path), labels_sha256=file_hash(labels_path))
    write_json(directory / "dataset.json", manifest)
    protocol = ResearchProtocol(name="NVIDIA disjoint development v4",
        dataset_manifest="dataset.json", execution_mode="live", model_snapshot=models,
        output_allowances=[512, 2048], systems=["model-only-v0"],
        budgets=[{"id": "nvidia-free", "constraints": {
            "max_cost_usd": "0", "max_latency_ms": 120000,
            "max_total_tokens": 8192, "max_model_calls": 1,
            "max_tool_calls": 0, "max_verification_calls": 0,
            "accounting_mode": "best_effort"}}],
        global_max_cost_usd="0", development_spend_authorized=True,
        authorization_record="../../authorization.json", quality_cost_weight_per_usd=0,
        quality_token_weight_per_1k=0.1, minimum_cell_tasks=10, frozen=False)
    protocol_path = directory / "protocol.json"
    write_json(protocol_path, protocol.model_dump(mode="json"))
    write_json(RUN / "allocation.json", {
        "version": "nvidia-development-v5", "seed": SEED,
        "dataset_source": manifest["source"], "dataset_revision": manifest["source_revision"],
        "public_sha256": file_hash(public_path), "labels_sha256": file_hash(labels_path),
        "protocol_sha256": file_hash(protocol_path),
        "counts": {name: len(rows) for name, rows in selected.items()},
        "task_ids": {name: sorted(row["id"] for row in rows) for name, rows in selected.items()},
        "excluded_prior_allocations": len(used),
        "model_ids": [m.id for m in models],
        "note": "Development-only task IDs from GSM8K train split; official test prompts and labels were not read."})
    specification = {
        "version": "nvidia-panel-v5", "seed": SEED, "workers": 1,
        "minimum_start_interval_seconds": 4.0, "http_timeout_seconds": 90,
        "max_calls": 1, "counts": {name: len(rows) for name, rows in selected.items()},
        "allowances": [512, 2048], "model_snapshot": [m.model_dump() for m in models],
        "sampling": {"temperature": 1.0, "top_p": 0.95, "stream": False,
                     "thinking": "provider model default", "seed": None,
                     "tools": False, "automatic_retries": 0},
        "development_usage": "Train and calibration splits fit conditional quality; disjoint pilot split estimates paired outcome/resource variability. No inferential confirmatory claims.",
        "source_sha256": provenance()["source_sha256"],
        "dataset_sha256": file_hash(directory / "dataset.json"),
        "protocol_sha256": file_hash(protocol_path),
        "authorization_sha256": file_hash(RUN / "authorization.json"),
    }
    write_json(RUN / "study.json", specification)
    store.engine.dispose()
    return {"prepared": str(RUN), "tasks": specification["counts"],
            "calls": sum(specification["counts"].values()) * len(models) * 2,
            "models": [m.provider_model_id for m in models],
            "source_sha256": specification["source_sha256"],
            "official_test_outcomes_seen": False, "paid_cap_usd": "0"}


if __name__ == "__main__":
    print(json.dumps(prepare(), indent=2))
