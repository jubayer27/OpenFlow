"""Bounded, synthetic-only dashboard demo. No credentials, files or provider dispatch."""

from typing import Literal

from pydantic import Field

from computeflow.contracts import ComputeBudget, ModelDescriptor, PolicyConfig, TaskProfile, Usage
from computeflow.research.contracts import Strict
from computeflow.research.data import digest
from computeflow.research.gain_replay import replay
from computeflow.research.paired_gain import Action, Observation, fit_gain, gain_key


class GainDemoRequest(Strict):
    scenario: Literal["rescue", "harm", "low_support", "unknown_usage"] = "rescue"
    max_model_calls: int = Field(default=2, ge=1, le=2, strict=True)
    max_total_tokens: int = Field(default=256, ge=0, le=512, strict=True)


def run_gain_demo(config: GainDemoRequest) -> dict:
    models = tuple(ModelDescriptor(
        id=name, provider="mock", tier="small", context_limit=1024, output_limit=128,
        input_micro_usd_per_1k=1, output_micro_usd_per_1k=1, price_snapshot_id="synthetic-v1",
    ) for name in ("source", "alternative-a", "alternative-b"))
    actions = [Action(model_id=m.id, allowance=64) for m in models]
    task = TaskProfile(family="math", difficulty=0.2, context_tokens=10, output_token_estimate=64)
    count = 2 if config.scenario == "low_support" else 80
    rows = []
    for split, size in (("train", count), ("calibration", count), ("replay", 12)):
        for i in range(size):
            for index, action in enumerate(actions):
                score = int(index == 0) if config.scenario == "harm" else int(index == 1)
                rows.append(Observation(
                    task_id=f"{split}-{i}", group_id=f"{split}-{i}", split=split,
                    synthetic=True, profile=task, action=action,
                    signal="length" if index == 0 and config.scenario != "harm" else "stop",
                    score=score, usage=None if config.scenario == "unknown_usage" and
                    split == "replay" and index == 0 else Usage(input_tokens=10, output_tokens=40),
                ))
    fitting = [r for r in rows if r.split != "replay"]
    artifact = fit_gain(fitting, digest(["synthetic-dashboard-gain-v1", config.scenario]), models, actions)
    report = replay(fitting, [r for r in rows if r.split == "replay"], artifact, models, actions[0],
                    ComputeBudget(max_model_calls=config.max_model_calls,
                                  max_total_tokens=config.max_total_tokens),
                    PolicyConfig(name="paired-gain-demo"))
    signal = "stop" if config.scenario == "harm" else "length"
    predictions = []
    for action in actions[1:]:
        cell = artifact.cells[gain_key(task, actions[0], signal, action)]
        predictions.append({"model_id": action.model_id, "allowance": action.allowance,
                            "rescue": cell.rescue, "harm": cell.harm, "mean": cell.mean,
                            "lower": cell.gain_lower, "upper": cell.gain_upper,
                            "supported": cell.supported, "train_tasks": cell.train_tasks,
                            "calibration_tasks": cell.calibration_tasks})
    return {**report, "config": config.model_dump(), "predictions": predictions,
            "source_model": "source", "source_signal": signal,
            "minimum_cell_tasks": artifact.minimum,
            "notice": "Synthetic fixture replay only. No live inference or model-quality advantage established."}
