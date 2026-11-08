"""Immutable, checksum-addressed deterministic policies."""

import hashlib
import json

from computeflow.contracts import PolicyConfig
from computeflow.storage import Store


def checksum(config: PolicyConfig) -> str:
    return hashlib.sha256(json.dumps(config.model_dump(), sort_keys=True).encode()).hexdigest()


def ensure_defaults(store: Store) -> None:
    for policy_id, name, mode in (
        ("computeflow-v0", "ComputeFlow adaptive", "adaptive"),
        ("static-router-v0", "Static difficulty router", "static"),
        ("always-small-v0", "Always small", "always_small"),
        ("always-medium-v0", "Always medium", "always_medium"),
        ("always-large-v0", "Always large", "always_large"),
        ("cascade-v0", "Greedy cascade", "cascade"),
        ("model-only-v0", "ComputeFlow model only", "model_only"),
        ("task-aware-v1", "Task-aware heuristic router", "task_aware"),
        ("compound-v1", "Compound DAG and Step-Verified Micro-Router", "compound"),
        ("bard-sr-v1", "Local Brain BARD-SR Sub-Task Router", "bard_sr"),
    ):
        config = PolicyConfig(
            name=name,
            routing_mode=mode,
            adaptive_tokens=mode in ("adaptive", "compound", "bard_sr"),
        )
        store.add_policy(policy_id, config.model_dump(), checksum(config))
