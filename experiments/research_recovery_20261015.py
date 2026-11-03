"""Bounded, reservation-backed NVIDIA setting diagnostic; not benchmark evidence."""
import asyncio
import json
import sys
from pathlib import Path

from computeflow.registry import catalog
from computeflow.research.contracts import ResearchProtocol, SpendAuthorization
from computeflow.research.data import file_hash
from computeflow.research.panel import collect
from computeflow.research.runner import provenance, write_json
from computeflow.storage import Store

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / "experiments/runs/nvidia-recovery-2026-10-15"
DB = "sqlite:///" + str(ROOT / "computeflow.db")


def prepare():
    if RUN.exists():
        raise ValueError("Preserve the existing diagnostic; never overwrite or redispatch")
    pool = json.loads((ROOT / "docs/models/NVIDIA_STUDY_POOL_v2.json").read_text())
    store = Store(DB)
    wanted = {"nvidia/nemotron-3.5-lightning-30b-a3b", "nvidia/nemotron-3-super-120b-a12b"}
    models = sorted((m for m in catalog(store, "live")
                     if m.provider == pool["public_connection"]["id"]
                     and m.provider_model_id in wanted), key=lambda m: m.id)
    store.engine.dispose()
    if {m.provider_model_id for m in models} != wanted or any(
            m.input_micro_usd_per_1k or m.output_micro_usd_per_1k for m in models):
        raise ValueError("Expected two configured NVIDIA models with zero trial rates")
    directory = RUN / "development/0"
    directory.mkdir(parents=True, mode=0o700)
    tasks = [{"id": "recovery-arithmetic-01", "split": "pilot", "family": "math",
              "prompt": "Calculate 17 + 25. Give only the decimal answer after ####.", "expected_format": "text"},
             {"id": "recovery-arithmetic-02", "split": "pilot", "family": "math",
              "prompt": "Calculate 9 * 7. Give only the decimal answer after ####.", "expected_format": "text"}]
    write_json(directory / "public.json", tasks)
    write_json(directory / "labels.private.json", {"recovery-arithmetic-01": "42",
                                                  "recovery-arithmetic-02": "63"})
    write_json(directory / "dataset.json", {
        "version": "research-dataset-v1", "synthetic": False,
        "source": "Author-created two-item service diagnostic; not a benchmark",
        "source_revision": "2026-10-15-v1", "license": "Author-created arithmetic prompts",
        "public_file": "public.json", "public_sha256": file_hash(directory / "public.json"),
        "labels_file": "labels.private.json", "labels_sha256": file_hash(directory / "labels.private.json")})
    write_json(RUN / "authorization.json", SpendAuthorization(
        authorizer="Md Jubayer Islam", approved_on="2026-10-15", max_cost_usd="0",
        scope="Owner explicitly confirmed available free NVIDIA quota and no paid charges on 2026-10-15; NVIDIA only, zero USD.").model_dump(mode="json"))
    protocol = ResearchProtocol(name="NVIDIA explicit non-thinking recovery diagnostic",
        dataset_manifest="dataset.json", execution_mode="live", model_snapshot=models,
        generation={"enable_thinking": False, "temperature": 1.0, "top_p": 0.95,
                    "http_timeout_seconds": 120},
        output_allowances=[512], systems=["model-only-v0"],
        budgets=[{"id": "free-diagnostic", "constraints": {
            "max_cost_usd": "0", "max_latency_ms": 150000, "max_total_tokens": 8192,
            "max_model_calls": 1, "max_verification_calls": 0, "max_tool_calls": 0,
            "accounting_mode": "best_effort"}}], global_max_cost_usd="0",
        development_spend_authorized=True, authorization_record="../../authorization.json")
    write_json(directory / "protocol.json", protocol.model_dump(mode="json"))
    write_json(RUN / "study.json", {"version": "nvidia-recovery-2026-10-15-v1",
        "workers": 1, "minimum_start_interval_seconds": 4,
        "http_timeout_seconds": 120, "source_sha256": provenance()["source_sha256"],
        "maximum_calls": 4, "cash_cap_usd": "0", "retry_count": 0,
        "generation": protocol.generation.model_dump(),
        "official_sources_verified_on": "2026-10-15",
        "sources": ["https://build.nvidia.com/nvidia/nemotron-3.5-lightning-30b-a3b/build",
                    "https://build.nvidia.com/nvidia/nemotron-3-super-120b-a12b/build",
                    "https://docs.nvidia.com/nim/large-language-models/2.0.10/get-started/advanced/get-started-nemotron-3.5-lightning.html"],
        "notice": "Service setting diagnostic only. Not train/calibration, variance, power, or official-test evidence."})
    print(json.dumps({"prepared": str(RUN), "maximum_calls": 4, "paid_cap_usd": "0"}))


if __name__ == "__main__":
    if sys.argv[1:] == ["prepare"]:
        prepare()
    elif sys.argv[1:] == ["collect"]:
        print(json.dumps(asyncio.run(collect(RUN, "development", DB))))
    else:
        raise SystemExit("Use prepare or collect; collection never retries uncertain actions")
