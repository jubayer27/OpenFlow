"""Immutable, checksum-addressed deterministic policies."""

import hashlib
import json

from computeflow.contracts import PolicyConfig
from computeflow.storage import Store


def checksum(config: PolicyConfig) -> str:
    return hashlib.sha256(json.dumps(config.model_dump(), sort_keys=True).encode()).hexdigest()


def ensure_defaults(store: Store) -> None:
    for row in (
        ("computeflow-v0", "ComputeFlow adaptive", "adaptive", "heuristic", "v2"),
        ("static-router-v0", "Static difficulty router", "static", "heuristic", "v2"),
        ("always-small-v0", "Always small", "always_small", "heuristic", "v2"),
        ("always-medium-v0", "Always medium", "always_medium", "heuristic", "v2"),
        ("always-large-v0", "Always large", "always_large", "heuristic", "v2"),
        ("cascade-v0", "Greedy cascade", "cascade", "heuristic", "v2"),
        ("model-only-v0", "ComputeFlow model only", "model_only", "heuristic", "v2"),
        ("task-aware-v1", "Task-aware heuristic router", "task_aware", "heuristic", "v2"),
        ("compound-v1", "Compound DAG and Step-Verified Micro-Router", "compound", "heuristic", "v2"),
        ("compound-v2-logistic", "OpenFlow v2 Learned Continuation - Logistic", "compound", "logistic", "v2"),
        ("compound-v2-mlp", "OpenFlow v2 Learned Continuation - MLP", "compound", "mlp", "v2"),
        ("compound-v2-gbdt", "OpenFlow v2 Learned Continuation - GBDT", "compound", "gbdt", "v2"),
        ("compound-v3-logistic", "OpenFlow v3 Learned Continuation - Logistic", "compound", "logistic", "v3"),
        ("compound-v3-mlp", "OpenFlow v3 Learned Continuation - MLP", "compound", "mlp", "v3"),
        ("compound-v3-gbdt", "OpenFlow v3 Learned Continuation - GBDT", "compound", "gbdt", "v3"),
        ("openflow-v1.1", "OpenFlow v1_1 Auto 6D Gate and r3 MLP", "compound", "mlp", "v3"),
        ("bard-sr-v1", "Local Brain BARD-SR Sub-Task Router", "bard_sr", "heuristic", "v2"),
    ):
        policy_id, name, mode, controller_family, controller_rev = row
        config = PolicyConfig(
            name=name,
            routing_mode=mode,
            adaptive_tokens=mode in ("adaptive", "compound", "bard_sr"),
            continuation_controller_family=controller_family,
            continuation_controller_revision=controller_rev,
        )
        store.add_policy(policy_id, config.model_dump(), checksum(config))
