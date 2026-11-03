"""One-continuation development replay. Never imports a provider or reads test labels."""

import argparse
import json
import random
import time
from dataclasses import asdict
from pathlib import Path

from computeflow.contracts import ComputeBudget, ModelDescriptor, PolicyConfig
from computeflow.ledger import BudgetLedger
from computeflow.planner import plan
from computeflow.research.data import digest
from computeflow.research.paired_gain import (
    Action,
    GainArtifact,
    Observation,
    fit_gain,
    gain_key,
    select_gain,
    snapshot,
    validate_panel,
)
from computeflow.research.quality import fit_quality, response_estimate, select_action


def conditional_rows(rows: list[Observation]) -> list[dict]:
    return [{"task_id": r.task_id, "split": r.split, "synthetic": r.synthetic,
             "family": r.profile.family, "difficulty": r.profile.difficulty,
             "model_id": r.action.model_id, "allowance": r.action.allowance,
             "signal": r.signal, "score": r.score} for r in rows]


def interval(values: list[float], *, seed: int = 42, draws: int = 2000) -> list[float]:
    rng = random.Random(seed)
    samples = sorted(sum(rng.choice(values) for _ in values)/len(values) for _ in range(draws))
    return [samples[int(0.025*draws)], samples[min(draws-1, int(0.975*draws))]]


def replay(fitting: list[Observation], rows: list[Observation], artifact: GainArtifact,
           models: tuple[ModelDescriptor, ...], source: Action, budget: ComputeBudget,
           policy: PolicyConfig) -> dict:
    # Rebuild rather than trusting caller-supplied artifact identities or altered cells.
    rebuilt = fit_gain(fitting, artifact.dataset_sha256, models, artifact.actions,
                       minimum=artifact.minimum, alpha=artifact.alpha)
    if rebuilt.sha256 != artifact.sha256:
        raise ValueError("Fitting evidence/artifact mismatch")
    panels = validate_panel(rows, artifact.actions, synthetic=artifact.synthetic,
                            allowed_splits={"replay"})
    if any(digest(r.task_id) in artifact.fitting_task_hashes or
           digest(r.group_id) in artifact.fitting_group_hashes for r in rows):
        raise ValueError("Replay task/group overlaps fitting evidence")
    if source not in artifact.actions or snapshot(models) != artifact.model_snapshot_sha256:
        raise ValueError("Source or model snapshot mismatch")
    quality = fit_quality(conditional_rows(fitting), artifact.dataset_sha256, list(models),
                          sorted({a.allowance for a in artifact.actions}), artifact.minimum,
                          artifact.synthetic)
    arms = {name: [] for name in ("keep_source", "conditional_success", "paired_mean", "paired_bound")}
    timing, calibration = [], []
    for panel in panels.values():
        by_action = {r.action.key: r for r in panel}
        first = by_action[source.key]
        source_model = next(m for m in models if m.id == source.model_id)
        initial = plan(first.profile, budget, (source_model,), output_allowance=source.allowance)
        # Prediction diagnostics are evaluated separately from policy selection.
        for destination in artifact.actions:
            cell = artifact.cells.get(gain_key(first.profile, source, first.signal, destination))
            if cell is not None and cell.supported:
                other = by_action[destination.key]
                calibration.append(((cell.rescue - int(first.score == 0 and other.score == 1))**2,
                                    (cell.harm - int(first.score == 1 and other.score == 0))**2))
        for name, results in arms.items():
            ledger = BudgetLedger(budget)
            chosen = None
            final = None
            admitted_source = initial is not None and initial.max_output_tokens == source.allowance
            if admitted_source and ledger.reserve("source", initial):
                ledger.settle("source", first.usage, source_model)
                final = first
                healthy = first.usage is not None and first.usage.known and not ledger.snapshot().violations
                started = time.perf_counter()
                if healthy and first.signal != "error" and name != "keep_source":
                    if name == "conditional_success":
                        current = response_estimate(quality, first.profile, initial, first.signal)
                        if current is not None:
                            chosen = select_action(
                                quality, first.profile, ledger.remaining_budget(), models, policy,
                                previous=initial, signal=first.signal, revision=2,
                                current_quality=(current.probability, current.lower, current.upper))
                    else:
                        chosen = select_gain(
                            artifact, first.profile, ledger.remaining_budget(), models, policy,
                            previous=initial, signal=first.signal, source_usage_known=True,
                            use_bounds=name == "paired_bound")
                timing.append((time.perf_counter()-started)*1000)
                if chosen is not None:
                    if not ledger.reserve("continuation", chosen):
                        raise ValueError("Planner returned unreservable action")
                    final = by_action[(chosen.model_id, chosen.max_output_tokens)]
                    ledger.settle("continuation", final.usage,
                                  next(m for m in models if m.id == chosen.model_id))
            state = ledger.snapshot()
            results.append({"score": final.score if final else 0,
                            "visible": bool(final and final.final_visible),
                            "escalated": chosen is not None,
                            "rescue": int(chosen is not None and first.score == 0 and final.score == 1),
                            "harm": int(chosen is not None and first.score == 1 and final.score == 0),
                            "known_tokens": sum(r.usage.total_tokens for r in
                                ([first, final] if chosen is not None else [first] if final else [])
                                if r.usage is not None and r.usage.known),
                            "unknown_actions": sum(r.usage is None or not r.usage.known for r in
                                ([first, final] if chosen is not None else [first] if final else [])),
                            "ledger": asdict(state)})
    summaries = {}
    for name, results in arms.items():
        unknown = sum(r["unknown_actions"] for r in results)
        summaries[name] = {
            "tasks": len(results), "successes": sum(r["score"] for r in results),
            "coverage": sum(r["visible"] for r in results)/len(results),
            "escalations": sum(r["escalated"] for r in results),
            "rescues": sum(r["rescue"] for r in results), "harms": sum(r["harm"] for r in results),
            "known_token_subtotal": sum(r["known_tokens"] for r in results),
            "total_tokens": None if unknown else sum(r["known_tokens"] for r in results),
            "unknown_actions": unknown,
            "uncertain_reserved_tokens": sum(
                r["ledger"]["reserved_tokens"]-r["known_tokens"] for r in results
                if r["unknown_actions"]),
            "reservation_violations": sum(len(r["ledger"]["violations"]) for r in results)}
    baseline = arms["conditional_success"]
    comparisons = {}
    for name in ("paired_mean", "paired_bound"):
        pairs = list(zip(arms[name], baseline))
        differences = [a["score"]-b["score"] for a, b in pairs]
        tokens = [a["known_tokens"]-b["known_tokens"] for a, b in pairs]
        comparisons[name] = {"success_difference": sum(differences)/len(differences),
                             "success_difference_interval": interval(differences),
                             "token_difference": None if any(
                                 a["unknown_actions"] or b["unknown_actions"] for a, b in pairs)
                             else sum(tokens)/len(tokens),
                             "token_difference_interval": None if any(
                                 a["unknown_actions"] or b["unknown_actions"] for a, b in pairs)
                             else interval(tokens)}
    return {"version": "paired-gain-replay-v1", "synthetic": artifact.synthetic,
            "development_only": True, "provider_calls": 0, "artifact_sha256": artifact.sha256,
            "replay_rows_sha256": digest(sorted([r.model_dump(mode="json") for r in rows],
                key=lambda r: (r["task_id"], r["action"]["model_id"], r["action"]["allowance"]))),
            "arms": summaries, "paired_comparisons": comparisons,
            "calibration": {"supported_pairs": len(calibration),
                            "possible_pairs": len(panels)*(len(artifact.actions)-1),
                            "rescue_brier": sum(r[0] for r in calibration)/len(calibration)
                            if calibration else None,
                            "harm_brier": sum(r[1] for r in calibration)/len(calibration)
                            if calibration else None},
            "selection_ms": {"total": sum(timing), "decisions": len(timing)},
            "notice": "Offline counterfactual replay; no causal, novelty or model-advantage claim"}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--synthetic-demo", type=Path, required=True)
    args = parser.parse_args()
    from computeflow.contracts import TaskProfile, Usage

    models = tuple(ModelDescriptor(id=name, provider="mock", tier="small", context_limit=1024,
                   output_limit=128, input_micro_usd_per_1k=1, output_micro_usd_per_1k=1,
                   price_snapshot_id="synthetic-v1") for name in ("source", "rescue", "harm"))
    actions = [Action(model_id=m.id, allowance=64) for m in models]
    rows = [Observation(task_id=f"{split}-{i}", group_id=f"{split}-{i}", split=split,
                        synthetic=True, profile=TaskProfile(family="math", difficulty=0.2,
                        context_tokens=10, output_token_estimate=64), action=a,
                        signal="length" if a.model_id == "source" else "stop",
                        score=int(a.model_id == "rescue"), usage=Usage(input_tokens=10, output_tokens=40))
            for split, count in (("train", 80), ("calibration", 80), ("replay", 12))
            for i in range(count) for a in actions]
    fitting = [r for r in rows if r.split != "replay"]
    artifact = fit_gain(fitting, digest("synthetic-gain-demo-v1"), models, actions)
    result = replay(fitting, [r for r in rows if r.split == "replay"], artifact, models, actions[0],
                    ComputeBudget(max_model_calls=2, max_total_tokens=256),
                    PolicyConfig(name="paired-gain-demo"))
    # Exclusive creation preserves prior acceptance runs.
    with args.synthetic_demo.open("x") as output:
        json.dump(result, output, indent=2)
        output.write("\n")
    print(json.dumps({"synthetic": True, "provider_calls": 0, "report": str(args.synthetic_demo)}))


if __name__ == "__main__":
    main()
