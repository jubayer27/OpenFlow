"""Synthetic models for offline contract testing only."""

from computeflow.contracts import ModelDescriptor

MODELS = (
    ModelDescriptor(
        id="mock-small",
        provider="mock",
        tier="small",
        context_limit=8192,
        output_limit=1024,
        input_micro_usd_per_1k=100,
        output_micro_usd_per_1k=200,
        price_snapshot_id="synthetic-v1",
    ),
    ModelDescriptor(
        id="mock-medium",
        provider="mock",
        tier="medium",
        context_limit=8192,
        output_limit=2048,
        input_micro_usd_per_1k=500,
        output_micro_usd_per_1k=1000,
        price_snapshot_id="synthetic-v1",
    ),
    ModelDescriptor(
        id="mock-large",
        provider="mock",
        tier="large",
        context_limit=8192,
        output_limit=4096,
        input_micro_usd_per_1k=1500,
        output_micro_usd_per_1k=3000,
        price_snapshot_id="synthetic-v1",
    ),
)
