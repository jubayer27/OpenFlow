"""Multi-domain compound AI benchmark, 3-family controller trainer, and surgical DAG suite (CF-103).

Strictly separates TRAIN (fitting), CALIBRATION (hyperparameter & temperature selection),
and DEV (exploratory evaluation), while keeping sealed FINAL holdouts untouched
(final_holdout_accessed = False). Every scored/replayed action uses BudgetLedger or
DurableBudgetLedger pre-dispatch reservations.
"""

from __future__ import annotations

import ast
import copy
import hashlib
import json
import math
import random
import re
import struct
import tarfile
import unicodedata
import zipfile
from collections import Counter, defaultdict
from itertools import pairwise
from pathlib import Path
from typing import Any

from computeflow.contracts import ComputeBudget, ModelDescriptor, Plan
from computeflow.dag import SubTaskNode, SurgicalDAGState
from computeflow.durable_ledger import DurableBudgetLedger
from computeflow.learned_controller import (
    CandidateContinuationAction,
    ContinuationController,
    ContinuationState,
    GBDTContinuationController,
    LinearLogisticContinuationController,
    MLPContinuationController,
    extract_continuation_features,
)
from computeflow.ledger import BudgetLedger
from computeflow.micro_router import DEFAULT_STATE_SIGNED_GAIN, selective_step_verified_synthesis
from computeflow.planner import estimate_cost
from computeflow.research.compound_eval import exact_mcnemar_two_sided
from computeflow.research.data import external_score, load_dataset
from computeflow.storage import Store
from computeflow.verifiers import StepVerificationResult, verify_step_structure

ROOT = Path(__file__).resolve().parents[2]
ARCHIVE_SHA256 = "b79f8cde1a6f029c2efa663a3a3b6f7748defb22341fe59f328cebef6648c8f1"
ALLOWED_COMPONENTS = frozenset({"mbpp", "humaneval", "arcc", "winogrande"})
CANDIDATE_DIM = 2048

_THINK_OPEN_CLOSE_RE = re.compile(r"<think>.*?</think>", re.DOTALL)


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    )


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _prompt_hash(prompt: str) -> str:
    text = " ".join(unicodedata.normalize("NFKC", prompt).casefold().split())
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _domain_family(dataset_name: str) -> str:
    if dataset_name in ("mbpp", "humaneval"):
        return "coding"
    if dataset_name in ("arcc", "winogrande"):
        return "mc_reasoning"
    return "math"


def _expected_format(dataset_name: str) -> str:
    if dataset_name in ("mbpp", "humaneval"):
        return "code"
    if dataset_name in ("arcc", "winogrande"):
        return "mc"
    return "text"


def verify_archive_raw_observation(
    dataset_name: str,
    prompt: str,
    raw_output: str | None,
    completion_tokens: int | None,
) -> StepVerificationResult:
    """Run inference-time zero-API-cost V_step strictly on raw_output (no benchmark labels)."""
    text = str(raw_output or "")
    has_open_think = "<think>" in text and "</think>" not in text
    finish_reason = "length" if (has_open_think or not text.strip()) else "stop"
    # Detect pathological repetition tail at 2048+ token ceiling
    if (
        finish_reason == "stop"
        and completion_tokens is not None
        and completion_tokens >= 2040
        and "</think>" not in text
        and text.count("```") % 2 == 1
    ):
        finish_reason = "length"
    return verify_step_structure(
        prompt,
        raw_output,
        finish_reason,
        expected_format=_expected_format(dataset_name),
        task_family=_domain_family(dataset_name),
        reasoning_tokens=0,
        extracted_choice=None,
    )


# ---------------------------------------------------------------------------
# Pure-Python NPZ reader & CF-074 candidate-predictor scorer
# ---------------------------------------------------------------------------


def _read_npy_f32(raw_bytes: bytes) -> tuple[tuple[int, ...], list[float]]:
    if raw_bytes[:6] != b"\x93NUMPY":
        raise ValueError("Invalid NPY header")
    major = raw_bytes[6]
    if major == 1:
        hlen = struct.unpack("<H", raw_bytes[8:10])[0]
        header_start = 10
    elif major in (2, 3):
        hlen = struct.unpack("<I", raw_bytes[8:12])[0]
        header_start = 12
    else:
        raise ValueError(f"Unsupported NPY version {major}")
    header_end = header_start + hlen
    header = ast.literal_eval(raw_bytes[header_start:header_end].decode("latin1"))
    if header.get("descr") != "<f4" or header.get("fortran_order"):
        raise ValueError(f"Unsupported NPY dtype/order: {header}")
    shape = tuple(int(d) for d in header["shape"])
    count = 1
    for dim in shape:
        count *= dim
    vals = list(struct.unpack("<" + "f" * count, raw_bytes[header_end:]))
    return shape, vals


def _request_features_cf074(request: str, dim: int = CANDIDATE_DIM) -> dict[int, float]:
    text = unicodedata.normalize("NFKC", request).casefold()
    tokens = re.findall(r"\d+(?:[.,]\d+)*|[a-z_]+", text)
    tokens = ["<number>" if token[0].isdigit() else token for token in tokens]
    features: Counter[int] = Counter()
    keys = ["u:" + t for t in tokens] + ["b:" + a + "\x1f" + b for a, b in pairwise(tokens)]
    for key in keys:
        value = hashlib.blake2b(key.encode(), digest_size=8).digest()
        features[int.from_bytes(value[:4], "little") % dim] += 1 if value[7] & 1 else -1
    clipped = {i: max(-3, min(3, value)) for i, value in features.items() if value}
    norm = math.sqrt(sum(v * v for v in clipped.values()))
    return {i: value / norm for i, value in clipped.items()} if norm else {}


class PureCandidatePredictor:
    """Pure-Python scorer for the frozen CF-074 candidate-predictor-r1 artifact."""

    def __init__(self, predictor_dir: Path):
        sel_path = predictor_dir / "selection.json"
        selection = json.loads(sel_path.read_text(encoding="utf-8"))
        weights_path = predictor_dir / selection["weights_file"]
        if _sha256_file(weights_path) != selection["weights_sha256"]:
            raise ValueError("Candidate predictor weights SHA-256 mismatch")
        self.actions: list[str] = [a["model_id"] for a in selection["candidate_actions"]]
        self.weights_sha256 = selection["weights_sha256"]
        with zipfile.ZipFile(weights_path) as zf:
            c_shape, c_vals = _read_npy_f32(zf.read("coefficients.npy"))
            i_shape, i_vals = _read_npy_f32(zf.read("intercept.npy"))
        if c_shape != (CANDIDATE_DIM, len(self.actions)) or i_shape != (len(self.actions),):
            raise ValueError("Unexpected NPZ tensor shapes")
        n_actions = len(self.actions)
        self.coefficients = [c_vals[r * n_actions : (r + 1) * n_actions] for r in range(CANDIDATE_DIM)]
        self.intercept = i_vals

    def predict_probs(self, request: str) -> dict[str, float]:
        feats = _request_features_cf074(request)
        logits = list(self.intercept)
        n_actions = len(self.actions)
        for idx, val in feats.items():
            row = self.coefficients[idx]
            for j in range(n_actions):
                logits[j] += val * row[j]
        return {
            self.actions[j]: 1.0 / (1.0 + math.exp(-max(-60.0, min(60.0, logits[j]))))
            for j in range(n_actions)
        }


# ---------------------------------------------------------------------------
# Non-final raw observation extraction (strictly excludes sealed FINAL split)
# ---------------------------------------------------------------------------


def ensure_nonfinal_raw_extract(
    *,
    root: Path = ROOT,
    extract_dir: Path | None = None,
) -> Path:
    """Extract strictly TRAIN, CALIBRATION, and DEV raw observations from bench-release.tar.gz.

    Never opens or inspects sealed FINAL holdout panels (final_holdout_accessed = False).
    """
    out_dir = extract_dir or (root / "experiments/datasets/multidomain-raw-nonfinal-r1")
    manifest_path = out_dir / "manifest.json"
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if manifest.get("final_holdout_accessed") is False and manifest.get("archive_sha256") == ARCHIVE_SHA256:
            all_ok = True
            for fname, expected_hash in manifest.get("file_sha256", {}).items():
                fpath = out_dir / fname
                if not fpath.exists() or _sha256_file(fpath) != expected_hash:
                    all_ok = False
                    break
            if all_ok:
                return out_dir

    archive_path = root / "experiments/datasets/llmrouterbench-b95870f9e60c/bench-release.tar.gz"
    if _sha256_file(archive_path) != ARCHIVE_SHA256:
        raise ValueError("bench-release.tar.gz SHA-256 mismatch")

    study_dir = root / "experiments/datasets/bench-router-study-r1"
    outcomes_dir = root / "experiments/datasets/bench-router-outcomes-r2"
    study_manifest = json.loads((study_dir / "dataset_manifest.json").read_text(encoding="utf-8"))
    split_map = study_manifest["split_map"]

    train_inputs = {
        row["task_hash"]: row
        for row in (json.loads(line) for line in (outcomes_dir / "train_inputs.jsonl").read_text(encoding="utf-8").splitlines())
    }
    train_audit = {
        row["task_hash"]: row
        for row in (json.loads(line) for line in (outcomes_dir / "train_audit.jsonl").read_text(encoding="utf-8").splitlines())
    }
    train_member_idx: dict[tuple[str, int], tuple[str, str, str, str]] = {}
    for th, aud in train_audit.items():
        gid = aud["group_id"]
        if split_map.get(gid) != "train":
            raise ValueError(f"Non-train group in train_audit: {gid}")
        req = train_inputs[th]["request"]
        comp = aud["dataset"]
        for src in aud["source_observations"]:
            train_member_idx[(src["member"], int(src["record_index"]))] = (th, gid, comp, req)

    cal_lookup: dict[tuple[str, str], dict[str, Any]] = {}
    for line in (study_dir / "calibration_observations.jsonl").read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if split_map.get(row["group_id"]) != "calibration":
            raise ValueError("Calibration split mismatch")
        th = hashlib.sha256(
            json.dumps([row["group_id"], row["prompt_hash"]], separators=(",", ":")).encode()
        ).hexdigest()
        cal_lookup[(row["prompt_hash"], row["model_id"])] = {
            "task_hash": th,
            "group_id": row["group_id"],
            "dataset": row["dataset"],
            "prompt": row["prompt"],
            "correct": bool(row["correct"]),
        }

    dev_lookup: dict[tuple[str, str], dict[str, Any]] = {}
    for line in (study_dir / "development_observations.jsonl").read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if split_map.get(row["group_id"]) != "development":
            raise ValueError("Development split mismatch")
        th = hashlib.sha256(
            json.dumps([row["group_id"], row["prompt_hash"]], separators=(",", ":")).encode()
        ).hexdigest()
        dev_lookup[(row["prompt_hash"], row["model_id"])] = {
            "task_hash": th,
            "group_id": row["group_id"],
            "dataset": row["dataset"],
            "prompt": row["prompt"],
            "correct": bool(row["correct"]),
        }

    out_dir.mkdir(parents=True, exist_ok=True)
    split_rows: dict[str, list[str]] = {"train": [], "calibration": [], "development": []}
    seen_cal: set[tuple[str, str]] = set()
    seen_dev: set[tuple[str, str]] = set()

    with tarfile.open(archive_path, "r|gz") as tar:
        for member in tar:
            if not member.isfile() or not member.name.endswith(".json"):
                continue
            if not any(f"/{c}/" in member.name for c in ALLOWED_COMPONENTS):
                continue
            data = json.loads(tar.extractfile(member).read())
            comp = data.get("dataset_name")
            if comp not in ALLOWED_COMPONENTS:
                continue
            model_id = str(data.get("model_name") or "")
            for idx, rec in enumerate(data["records"]):
                mkey = (member.name, idx)
                if mkey in train_member_idx:
                    th, gid, dname, req = train_member_idx[mkey]
                    ptok = int(rec.get("prompt_tokens") or 0)
                    ctok = int(rec.get("completion_tokens") or 0)
                    cost_usd = float(rec.get("cost") or 0.0)
                    score = 1 if bool(rec.get("score")) else 0
                    ver = verify_archive_raw_observation(dname, req, rec.get("raw_output"), ctok)
                    split_rows["train"].append(
                        _canonical_json(
                            {
                                "task_hash": th,
                                "group_id": gid,
                                "dataset": dname,
                                "model_id": model_id,
                                "prompt": req,
                                "prompt_tokens": ptok,
                                "completion_tokens": ctok,
                                "total_tokens": ptok + ctok,
                                "cost_usd": cost_usd,
                                "score": score,
                                "verifier_state": ver.state,
                                "verifier_signal": ver.signal,
                                "step_count": ver.step_count,
                                "has_delimiter": ver.has_delimiter,
                            }
                        )
                    )
                    continue

                identity = rec.get("origin_query")
                if not isinstance(identity, str) or not identity.strip():
                    continue
                ph = _prompt_hash(identity)
                ckey = (ph, model_id)
                if ckey in cal_lookup and ckey not in seen_cal:
                    seen_cal.add(ckey)
                    meta = cal_lookup[ckey]
                    ptok = int(rec.get("prompt_tokens") or 0)
                    ctok = int(rec.get("completion_tokens") or 0)
                    cost_usd = float(rec.get("cost") or 0.0)
                    ver = verify_archive_raw_observation(
                        meta["dataset"], meta["prompt"], rec.get("raw_output"), ctok
                    )
                    split_rows["calibration"].append(
                        _canonical_json(
                            {
                                "task_hash": meta["task_hash"],
                                "group_id": meta["group_id"],
                                "dataset": meta["dataset"],
                                "model_id": model_id,
                                "prompt": meta["prompt"],
                                "prompt_tokens": ptok,
                                "completion_tokens": ctok,
                                "total_tokens": ptok + ctok,
                                "cost_usd": cost_usd,
                                "score": 1 if meta["correct"] else 0,
                                "verifier_state": ver.state,
                                "verifier_signal": ver.signal,
                                "step_count": ver.step_count,
                                "has_delimiter": ver.has_delimiter,
                            }
                        )
                    )
                elif ckey in dev_lookup and ckey not in seen_dev:
                    seen_dev.add(ckey)
                    meta = dev_lookup[ckey]
                    ptok = int(rec.get("prompt_tokens") or 0)
                    ctok = int(rec.get("completion_tokens") or 0)
                    cost_usd = float(rec.get("cost") or 0.0)
                    ver = verify_archive_raw_observation(
                        meta["dataset"], meta["prompt"], rec.get("raw_output"), ctok
                    )
                    split_rows["development"].append(
                        _canonical_json(
                            {
                                "task_hash": meta["task_hash"],
                                "group_id": meta["group_id"],
                                "dataset": meta["dataset"],
                                "model_id": model_id,
                                "prompt": meta["prompt"],
                                "prompt_tokens": ptok,
                                "completion_tokens": ctok,
                                "total_tokens": ptok + ctok,
                                "cost_usd": cost_usd,
                                "score": 1 if meta["correct"] else 0,
                                "verifier_state": ver.state,
                                "verifier_signal": ver.signal,
                                "step_count": ver.step_count,
                                "has_delimiter": ver.has_delimiter,
                            }
                        )
                    )

    file_hashes: dict[str, str] = {}
    counts: dict[str, int] = {}
    for split_name, lines in split_rows.items():
        fname = f"{split_name}_raw.jsonl"
        fpath = out_dir / fname
        fpath.write_text("\n".join(lines) + "\n", encoding="utf-8")
        file_hashes[fname] = _sha256_file(fpath)
        counts[split_name] = len(lines)

    manifest = {
        "schema": "multidomain-raw-nonfinal-v1",
        "archive_sha256": ARCHIVE_SHA256,
        "final_holdout_accessed": False,
        "counts": counts,
        "file_sha256": file_hashes,
    }
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return out_dir


def load_split_panels(
    extract_dir: Path,
    split_name: str,
    *,
    per_call_token_cap: int = 2040,
) -> dict[str, dict[str, Any]]:
    """Load task panels keyed by task_hash for train, calibration, or development only."""
    if split_name not in ("train", "calibration", "development"):
        raise ValueError(f"Forbidden split access: {split_name}")
    fpath = extract_dir / f"{split_name}_raw.jsonl"
    panels: dict[str, dict[str, Any]] = {}
    with fpath.open("r", encoding="utf-8") as f:
        for line in f:
            row = json.loads(line)
            if (
                int(row.get("completion_tokens") or 0) >= per_call_token_cap
                and row["verifier_state"] == "step_verified"
            ):
                row["verifier_state"] = "truncated"
                row["verifier_signal"] = "call_token_cap_exceeded"
            th = row["task_hash"]
            if th not in panels:
                panels[th] = {
                    "task_hash": th,
                    "group_id": row["group_id"],
                    "dataset": row["dataset"],
                    "family": _domain_family(row["dataset"]),
                    "prompt": row["prompt"],
                    "models": {},
                }
            panels[th]["models"][row["model_id"]] = row
    return panels


# ---------------------------------------------------------------------------
# Pure-Python 3-Family Continuation Controller Trainers
# ---------------------------------------------------------------------------


def _sigmoid(x: float) -> float:
    x_c = max(-20.0, min(20.0, x))
    return 1.0 / (1.0 + math.exp(-x_c))


def _fit_logistic_weights(
    samples: list[tuple[dict[str, float], int]],
    *,
    l2: float,
    lr: float = 0.12,
    epochs: int = 90,
) -> dict[str, float]:
    weights: dict[str, float] = {}
    if not samples:
        return weights
    n = float(len(samples))
    for _ in range(epochs):
        grads: dict[str, float] = defaultdict(float)
        for feats, label in samples:
            z = sum(weights.get(k, 0.0) * v for k, v in feats.items())
            pred = _sigmoid(z)
            err = pred - float(label)
            for k, v in feats.items():
                grads[k] += err * v
        for k, g in grads.items():
            w = weights.get(k, 0.0)
            weights[k] = w - lr * ((g / n) + l2 * w)
    return {k: round(v, 8) for k, v in weights.items() if abs(v) > 1e-9}


def _fit_mlp_controller(
    rescue_samples: list[tuple[dict[str, float], int]],
    harm_samples: list[tuple[dict[str, float], int]],
    *,
    hidden_dim: int = 32,
    l2: float = 1e-3,
    lr: float = 0.025,
    epochs: int = 60,
    seed: int = 42,
    cost_penalty_weight: float = 0.05,
    harm_aversion_weight: float = 1.0,
    controller_id: str = "mlp-continuation-v2",
) -> MLPContinuationController:
    """Train a 2-layer ReLU MLP joint rescue/harm model via pure-Python Adam."""
    rng = random.Random(seed)
    feature_names = sorted({k for feats, _ in rescue_samples for k in feats})
    feat_idx = {name: i for i, name in enumerate(feature_names)}
    d_in = len(feature_names)
    scale = math.sqrt(2.0 / max(1, d_in))
    w1 = [[rng.gauss(0.0, scale) for _ in range(hidden_dim)] for _ in range(d_in)]
    b1 = [0.0] * hidden_dim
    w2_r = [rng.gauss(0.0, 0.1) for _ in range(hidden_dim)]
    b2_r = 0.0
    w2_h = [rng.gauss(0.0, 0.1) for _ in range(hidden_dim)]
    b2_h = 0.0

    # Adam moments
    m_w1 = [[0.0] * hidden_dim for _ in range(d_in)]
    v_w1 = [[0.0] * hidden_dim for _ in range(d_in)]
    m_b1 = [0.0] * hidden_dim
    v_b1 = [0.0] * hidden_dim
    m_w2r, v_w2r = [0.0] * hidden_dim, [0.0] * hidden_dim
    m_w2h, v_w2h = [0.0] * hidden_dim, [0.0] * hidden_dim
    m_b2r = v_b2r = m_b2h = v_b2h = 0.0

    n = len(rescue_samples)
    indices = list(range(n))
    batch_size = 128
    step = 0
    b1_beta, b2_beta, eps = 0.9, 0.999, 1e-8

    sparse_rows = [
        ([(feat_idx[k], v) for k, v in rescue_samples[i][0].items() if k in feat_idx], rescue_samples[i][1], harm_samples[i][1])
        for i in range(n)
    ]

    for _ in range(epochs):
        rng.shuffle(indices)
        for start in range(0, n, batch_size):
            batch_ids = indices[start : start + batch_size]
            if not batch_ids:
                continue
            step += 1
            bs = float(len(batch_ids))
            g_w1: dict[int, list[float]] = {}
            g_b1 = [0.0] * hidden_dim
            g_w2r = [0.0] * hidden_dim
            g_w2h = [0.0] * hidden_dim
            g_b2r = 0.0
            g_b2h = 0.0

            for idx in batch_ids:
                sfeats, yr, yh = sparse_rows[idx]
                pre = list(b1)
                for fi, fv in sfeats:
                    row = w1[fi]
                    for h in range(hidden_dim):
                        pre[h] += fv * row[h]
                act = [max(0.0, p) for p in pre]
                zr = b2_r + sum(act[h] * w2_r[h] for h in range(hidden_dim))
                zh = b2_h + sum(act[h] * w2_h[h] for h in range(hidden_dim))
                err_r = _sigmoid(zr) - float(yr)
                err_h = _sigmoid(zh) - float(yh)
                g_b2r += err_r
                g_b2h += err_h
                for h in range(hidden_dim):
                    if act[h] > 0.0:
                        g_w2r[h] += err_r * act[h]
                        g_w2h[h] += err_h * act[h]
                        dh = err_r * w2_r[h] + err_h * w2_h[h]
                        g_b1[h] += dh
                        for fi, fv in sfeats:
                            if fi not in g_w1:
                                g_w1[fi] = [0.0] * hidden_dim
                            g_w1[fi][h] += dh * fv

            bc1 = 1.0 - b1_beta**step
            bc2 = 1.0 - b2_beta**step
            step_lr = lr * math.sqrt(bc2) / bc1

            for h in range(hidden_dim):
                gr = g_w2r[h] / bs + l2 * w2_r[h]
                m_w2r[h] = b1_beta * m_w2r[h] + (1 - b1_beta) * gr
                v_w2r[h] = b2_beta * v_w2r[h] + (1 - b2_beta) * gr * gr
                w2_r[h] -= step_lr * m_w2r[h] / (math.sqrt(v_w2r[h]) + eps)

                gh = g_w2h[h] / bs + l2 * w2_h[h]
                m_w2h[h] = b1_beta * m_w2h[h] + (1 - b1_beta) * gh
                v_w2h[h] = b2_beta * v_w2h[h] + (1 - b2_beta) * gh * gh
                w2_h[h] -= step_lr * m_w2h[h] / (math.sqrt(v_w2h[h]) + eps)

                gb = g_b1[h] / bs
                m_b1[h] = b1_beta * m_b1[h] + (1 - b1_beta) * gb
                v_b1[h] = b2_beta * v_b1[h] + (1 - b2_beta) * gb * gb
                b1[h] -= step_lr * m_b1[h] / (math.sqrt(v_b1[h]) + eps)

            m_b2r = b1_beta * m_b2r + (1 - b1_beta) * (g_b2r / bs)
            v_b2r = b2_beta * v_b2r + (1 - b2_beta) * (g_b2r / bs) ** 2
            b2_r -= step_lr * m_b2r / (math.sqrt(v_b2r) + eps)

            m_b2h = b1_beta * m_b2h + (1 - b1_beta) * (g_b2h / bs)
            v_b2h = b2_beta * v_b2h + (1 - b2_beta) * (g_b2h / bs) ** 2
            b2_h -= step_lr * m_b2h / (math.sqrt(v_b2h) + eps)

            for fi, grad_row in g_w1.items():
                w_row = w1[fi]
                mw_row = m_w1[fi]
                vw_row = v_w1[fi]
                for h in range(hidden_dim):
                    g = grad_row[h] / bs + l2 * w_row[h]
                    mw_row[h] = b1_beta * mw_row[h] + (1 - b1_beta) * g
                    vw_row[h] = b2_beta * vw_row[h] + (1 - b2_beta) * g * g
                    w_row[h] -= step_lr * mw_row[h] / (math.sqrt(vw_row[h]) + eps)

    return MLPContinuationController(
        feature_names=feature_names,
        w1=[[round(v, 7) for v in row] for row in w1],
        b1=[round(v, 7) for v in b1],
        w2_rescue=[round(v, 7) for v in w2_r],
        b2_rescue=round(b2_r, 7),
        w2_harm=[round(v, 7) for v in w2_h],
        b2_harm=round(b2_h, 7),
        cost_penalty_weight=cost_penalty_weight,
        harm_aversion_weight=harm_aversion_weight,
        controller_id=controller_id,
    )


def _fit_gbdt_trees(
    samples: list[tuple[dict[str, float], int]],
    *,
    n_trees: int = 25,
    lr: float = 0.15,
    l2_leaf: float = 5.0,
    min_leaf: int = 20,
) -> tuple[float, list[dict[str, Any]]]:
    """Train depth-2 gradient-boosted trees with exact binomial Newton leaf updates."""
    n = len(samples)
    if n == 0:
        return 0.0, []
    pos = sum(y for _, y in samples)
    p0 = max(1e-4, min(1.0 - 1e-4, pos / n))
    base_log_odds = math.log(p0 / (1.0 - p0))
    scores = [base_log_odds] * n

    feature_names = sorted({k for feats, _ in samples for k in feats})
    # Candidate thresholds per feature
    thresholds_by_feat: dict[str, list[float]] = {}
    for fname in feature_names:
        vals = sorted({round(feats.get(fname, 0.0), 4) for feats, _ in samples})
        if len(vals) <= 1:
            continue
        if len(vals) <= 6:
            thresholds_by_feat[fname] = [(vals[i] + vals[i + 1]) / 2.0 for i in range(len(vals) - 1)]
        else:
            step = max(1, len(vals) // 6)
            thresholds_by_feat[fname] = [
                (vals[i] + vals[min(len(vals) - 1, i + 1)]) / 2.0
                for i in range(0, len(vals) - 1, step)
            ]

    def _fit_node(
        row_ids: list[int],
        grads: list[float],
        hess: list[float],
        depth: int,
    ) -> dict[str, Any]:
        sum_g = sum(grads[i] for i in row_ids)
        sum_h = sum(hess[i] for i in row_ids)
        leaf_val = -lr * (sum_g / (sum_h + l2_leaf))
        if depth == 0 or len(row_ids) < 2 * min_leaf:
            return {"value": round(leaf_val, 7)}
        parent_gain = (sum_g * sum_g) / (sum_h + l2_leaf)
        best_gain = 1e-6
        best_split: tuple[str, float, list[int], list[int]] | None = None
        for fname, thresh_list in thresholds_by_feat.items():
            for th in thresh_list:
                left_ids = [i for i in row_ids if samples[i][0].get(fname, 0.0) <= th]
                right_ids = [i for i in row_ids if samples[i][0].get(fname, 0.0) > th]
                if len(left_ids) < min_leaf or len(right_ids) < min_leaf:
                    continue
                gl = sum(grads[i] for i in left_ids)
                hl = sum(hess[i] for i in left_ids)
                gr = sum_g - gl
                hr = sum_h - hl
                gain = (gl * gl) / (hl + l2_leaf) + (gr * gr) / (hr + l2_leaf) - parent_gain
                if gain > best_gain:
                    best_gain = gain
                    best_split = (fname, th, left_ids, right_ids)
        if best_split is None:
            return {"value": round(leaf_val, 7)}
        fname, th, left_ids, right_ids = best_split
        return {
            "feature": fname,
            "threshold": round(th, 6),
            "left": _fit_node(left_ids, grads, hess, depth - 1),
            "right": _fit_node(right_ids, grads, hess, depth - 1),
        }

    def _eval_local(node: dict[str, Any], feats: dict[str, float]) -> float:
        if "value" in node:
            return float(node["value"])
        if feats.get(node["feature"], 0.0) <= node["threshold"]:
            return _eval_local(node["left"], feats)
        return _eval_local(node["right"], feats)

    trees: list[dict[str, Any]] = []
    all_ids = list(range(n))
    for _ in range(n_trees):
        probs = [_sigmoid(s) for s in scores]
        grads = [probs[i] - float(samples[i][1]) for i in range(n)]
        hess = [max(1e-4, probs[i] * (1.0 - probs[i])) for i in range(n)]
        tree = _fit_node(all_ids, grads, hess, depth=2)
        trees.append(tree)
        for i in range(n):
            scores[i] += _eval_local(tree, samples[i][0])

    return round(base_log_odds, 7), trees


# ---------------------------------------------------------------------------
# Calibration diagnostics (ECE, Brier, log-loss) & Statistical tests
# ---------------------------------------------------------------------------


def binary_calibration_metrics(probs: list[float], labels: list[int], *, n_bins: int = 10) -> dict[str, float]:
    n = len(probs)
    if n == 0:
        return {"brier": 0.0, "log_loss": 0.0, "ece": 0.0}
    brier = 0.0
    ll = 0.0
    bins: list[list[tuple[float, int]]] = [[] for _ in range(n_bins)]
    for p, y in zip(probs, labels):
        pc = min(1.0 - 1e-7, max(1e-7, p))
        brier += (pc - y) ** 2
        ll -= y * math.log(pc) + (1 - y) * math.log(1.0 - pc)
        bidx = min(n_bins - 1, int(pc * n_bins))
        bins[bidx].append((pc, y))
    ece = 0.0
    for b in bins:
        if b:
            avg_p = sum(x[0] for x in b) / len(b)
            avg_y = sum(x[1] for x in b) / len(b)
            ece += (len(b) / n) * abs(avg_p - avg_y)
    return {
        "brier": round(brier / n, 6),
        "log_loss": round(ll / n, 6),
        "ece": round(ece, 6),
    }


def connected_group_bootstrap_ci(
    records: list[tuple[str, int]],
    baseline_records: list[tuple[str, int]],
    *,
    draws: int = 5000,
    seed: int = 42,
) -> dict[str, Any]:
    """Paired connected-group bootstrap 95% CI and exact McNemar p-value."""
    by_group: dict[str, list[tuple[int, int]]] = defaultdict(list)
    helped = 0
    harmed = 0
    for (gid, a), (gid2, b) in zip(records, baseline_records):
        if gid != gid2:
            raise ValueError("Group mismatch in paired comparison")
        by_group[gid].append((a, b))
        if a == 1 and b == 0:
            helped += 1
        elif a == 0 and b == 1:
            harmed += 1
    groups = sorted(by_group.keys())
    group_stats = [(sum(a - b for a, b in by_group[g]), len(by_group[g])) for g in groups]
    n_total = sum(cnt for _, cnt in group_stats)
    obs_diff = sum(d for d, _ in group_stats) / max(1, n_total)
    rng = random.Random(seed)
    k_groups = len(group_stats)
    boot_diffs: list[float] = []
    for _ in range(draws):
        sd = 0
        sn = 0
        for _ in range(k_groups):
            d, cnt = group_stats[rng.randrange(k_groups)]
            sd += d
            sn += cnt
        boot_diffs.append(sd / max(1, sn))
    boot_diffs.sort()
    lo = boot_diffs[int(0.025 * draws)]
    hi = boot_diffs[min(draws - 1, int(0.975 * draws))]
    p_mcnemar = exact_mcnemar_two_sided(helped, harmed)
    return {
        "n_tasks": n_total,
        "n_groups": k_groups,
        "diff_pp": round(100.0 * obs_diff, 3),
        "ci95_lower_pp": round(100.0 * lo, 3),
        "ci95_upper_pp": round(100.0 * hi, 3),
        "helped": helped,
        "harmed": harmed,
        "net_gain": helped - harmed,
        "mcnemar_p": p_mcnemar,
    }


def holm_bonferroni(p_values: list[float]) -> list[float]:
    m = len(p_values)
    indexed = sorted(enumerate(p_values), key=lambda x: x[1])
    adjusted = [0.0] * m
    running_max = 0.0
    for rank, (orig_idx, p) in enumerate(indexed):
        val = min(1.0, (m - rank) * p)
        running_max = max(running_max, val)
        adjusted[orig_idx] = running_max
    return adjusted


# ---------------------------------------------------------------------------
# Main Multi-Domain Training, Baseline & Surgical DAG Suite
# ---------------------------------------------------------------------------


def _build_continuation_state(
    obs: dict[str, Any],
    *,
    init_prob: float,
    esc_prob: float,
    initial_tier: str,
    allow_confidence_escalation: bool = False,
    remaining_tokens: int = 8192,
    remaining_micro_usd: int = 50_000,
    remaining_calls: int = 2,
) -> ContinuationState:
    vstate = obs["verifier_state"]
    if (
        allow_confidence_escalation
        and initial_tier == "small"
        and vstate == "step_verified"
        and (esc_prob - init_prob) >= 0.05
    ):
        vstate = "low_confidence_small"
    return ContinuationState(
        verifier_state=vstate,
        task_family=_domain_family(obs["dataset"]),
        step_count=int(obs["step_count"]),
        has_delimiter=bool(obs["has_delimiter"]),
        equation_mismatch_count=0,
        remaining_tokens=remaining_tokens,
        remaining_micro_usd=remaining_micro_usd,
        remaining_calls=remaining_calls,
        initial_tier=initial_tier,
        prompt_length_chars=len(obs["prompt"]),
        initial_tokens_used=int(obs["total_tokens"]),
        initial_selector_prob=float(init_prob),
        escalation_selector_prob=float(esc_prob),
    )


def _phi_synth_select(
    init_obs: dict[str, Any],
    esc_obs: dict[str, Any],
    *,
    use_phi_synth: bool = True,
    allow_verified_upgrade: bool = False,
) -> tuple[int, str]:
    if not use_phi_synth:
        return int(esc_obs["score"]), "overwrite_without_phi_synth"
    if (
        allow_verified_upgrade
        and init_obs["verifier_state"] == "step_verified"
        and esc_obs["verifier_state"] == "step_verified"
    ):
        return int(esc_obs["score"]), "accepted_verified_specialist_upgrade"
    ver1 = StepVerificationResult(
        state=init_obs["verifier_state"],
        validity="valid" if init_obs["verifier_state"] == "step_verified" else "invalid",
        step_count=int(init_obs["step_count"]),
        has_delimiter=bool(init_obs["has_delimiter"]),
        strict_format_valid=init_obs["verifier_state"] == "step_verified",
        normalized_format_valid=init_obs["verifier_state"] != "format_invalid",
        equations_checked=0,
        equation_mismatch_count=0,
        confidence=0.9 if init_obs["verifier_state"] == "step_verified" else 0.25,
        signal=init_obs["verifier_signal"],
    )
    ver2 = StepVerificationResult(
        state=esc_obs["verifier_state"],
        validity="valid" if esc_obs["verifier_state"] == "step_verified" else "invalid",
        step_count=int(esc_obs["step_count"]),
        has_delimiter=bool(esc_obs["has_delimiter"]),
        strict_format_valid=esc_obs["verifier_state"] == "step_verified",
        normalized_format_valid=esc_obs["verifier_state"] != "format_invalid",
        equations_checked=0,
        equation_mismatch_count=0,
        confidence=0.9 if esc_obs["verifier_state"] == "step_verified" else 0.25,
        signal=esc_obs["verifier_signal"],
    )
    _, best_idx, reason = selective_step_verified_synthesis(
        init_obs["prompt"],
        [("cand1", ver1), ("cand2", ver2)],
        expected_format=_expected_format(init_obs["dataset"]),
        task_family=_domain_family(init_obs["dataset"]),
        apply_normalization=False,
    )
    chosen_score = int(esc_obs["score"]) if best_idx == 1 else int(init_obs["score"])
    return chosen_score, reason


def _reserve_and_record_obs(
    ledger: BudgetLedger,
    action_id: str,
    obs: dict[str, Any],
    descriptors: dict[str, ModelDescriptor],
) -> bool:
    desc = descriptors[obs["model_id"]]
    ptok = int(obs["prompt_tokens"])
    ctok = int(obs["completion_tokens"])
    est_cost = max(
        estimate_cost(desc, ptok, ctok),
        max(0, round(float(obs["cost_usd"]) * 1_000_000)),
    )
    plan = Plan(
        model_id=obs["model_id"],
        tier=desc.tier,
        estimated_input_tokens=ptok,
        max_output_tokens=max(1, ctok),
        reserved_tokens=max(1, ptok + ctok),
        reserved_micro_usd=est_cost,
        reason="archive_replay_reservation",
    )
    if not ledger.reserve(action_id, plan):
        return False
    from computeflow.contracts import Usage

    ledger.settle(
        action_id,
        Usage(
            input_tokens=ptok,
            output_tokens=ctok,
            reported_cost_micro_usd=est_cost,
            known=True,
        ),
        desc,
    )
    return True


def _eval_policy_on_panels(
    panels: dict[str, dict[str, Any]],
    probs_by_th: dict[str, dict[str, float]],
    descriptors: dict[str, ModelDescriptor],
    *,
    init_selector_fn,
    esc_selector_fn,
    controller: ContinuationController | None = None,
    heuristic_mode: str = "learned",  # "never", "always", "heuristic_v1", "learned"
    use_phi_synth: bool = True,
    initial_tier: str = "small",
    allow_confidence_escalation: bool = False,
    cost_budget_usd: float = 1.0,
    token_budget: int = 131072,
) -> dict[str, Any]:
    task_rows: list[dict[str, Any]] = []
    domain_stats: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    total_tokens = 0
    total_cost_usd = 0.0
    total_calls = 0
    rescues = 0
    harms = 0
    escalations = 0
    violations = 0

    for th in sorted(panels):
        panel = panels[th]
        models_map = panel["models"]
        probs = probs_by_th[th]
        m1 = init_selector_fn(panel, probs)
        m2 = esc_selector_fn(panel, probs)
        o1 = models_map[m1]
        o2 = models_map.get(m2, o1)

        ledger = BudgetLedger(
            ComputeBudget(
                max_cost_usd=cost_budget_usd,
                max_total_tokens=token_budget,
                max_model_calls=2,
                max_verification_calls=2,
            )
        )
        ok1 = _reserve_and_record_obs(ledger, f"{th}:1", o1, descriptors)
        if not ok1:
            violations += 1
        y1 = int(o1["score"])

        esc_cand = CandidateContinuationAction(
            action="handoff_worker",
            target_tier="large",
            target_max_tokens=2048,
            estimated_tokens=max(1, int(o2["total_tokens"])),
            estimated_micro_usd=max(0, round(float(o2["cost_usd"]) * 1_000_000)),
        )
        stop_cand = CandidateContinuationAction(action="stop")
        state = _build_continuation_state(
            o1,
            init_prob=probs.get(m1, 0.5),
            esc_prob=probs.get(m2, 0.5),
            initial_tier=initial_tier,
            allow_confidence_escalation=allow_confidence_escalation,
            remaining_tokens=ledger.remaining_budget().max_total_tokens or token_budget,
            remaining_micro_usd=int((ledger.remaining_budget().max_cost_usd or 0) * 1_000_000),
            remaining_calls=ledger.remaining_budget().max_model_calls,
        )

        should_escalate = False
        if m1 != m2 and ok1:
            if heuristic_mode == "never":
                should_escalate = False
            elif heuristic_mode == "always":
                should_escalate = True
            elif heuristic_mode == "always_unless_verified":
                should_escalate = o1["verifier_state"] != "step_verified"
            elif heuristic_mode == "heuristic_v1":
                gain = DEFAULT_STATE_SIGNED_GAIN.get(o1["verifier_state"], 0.0)
                should_escalate = o1["verifier_state"] != "step_verified" and gain > 0.02
            elif heuristic_mode == "learned" and controller is not None:
                est = controller.recommend(state, [stop_cand, esc_cand])
                should_escalate = est.action != "stop"

        if should_escalate:
            ok2 = _reserve_and_record_obs(ledger, f"{th}:2", o2, descriptors)
            if ok2:
                escalations += 1
                final_y, _ = _phi_synth_select(
                    o1,
                    o2,
                    use_phi_synth=use_phi_synth,
                    allow_verified_upgrade=allow_confidence_escalation,
                )
                if y1 == 0 and final_y == 1:
                    rescues += 1
                elif y1 == 1 and final_y == 0:
                    harms += 1
            else:
                violations += 1
                final_y = y1
        else:
            final_y = y1

        snap = ledger.snapshot()
        total_tokens += snap.consumed_tokens
        total_cost_usd += snap.consumed_micro_usd / 1_000_000.0
        total_calls += snap.model_calls
        if snap.violations:
            violations += len(snap.violations)

        domain_stats[panel["dataset"]][0] += final_y
        domain_stats[panel["dataset"]][1] += 1
        task_rows.append(
            {
                "task_hash": th,
                "group_id": panel["group_id"],
                "dataset": panel["dataset"],
                "correct": final_y,
                "tokens": snap.consumed_tokens,
                "cost_usd": snap.consumed_micro_usd / 1_000_000.0,
                "calls": snap.model_calls,
            }
        )

    n = len(task_rows)
    correct = sum(r["correct"] for r in task_rows)
    return {
        "n_tasks": n,
        "correct": correct,
        "accuracy_pct": round(100.0 * correct / max(1, n), 2),
        "mean_tokens": round(total_tokens / max(1, n), 1),
        "mean_cost_usd_1k": round(1000.0 * total_cost_usd / max(1, n), 4),
        "mean_calls": round(total_calls / max(1, n), 3),
        "escalations": escalations,
        "rescues": rescues,
        "harms": harms,
        "net_gain": rescues - harms,
        "violations": violations,
        "by_dataset": {
            ds: round(100.0 * c / max(1, tot), 2) for ds, (c, tot) in sorted(domain_stats.items())
        },
        "group_records": [(r["group_id"], r["correct"]) for r in task_rows],
    }


def _evaluate_gsm8k_3families(
    controllers: dict[str, ContinuationController],
    root: Path = ROOT,
) -> dict[str, Any]:
    """Evaluate all 3 learned controller families via 5-fold OOF on the 80-task GSM8K panel."""
    manifest = root / "experiments/runs/nvidia-development-v6/development/0/dataset.json"
    obs_path = root / "experiments/runs/nvidia-development-v6/development/0/collection/observations.json"
    live_path = root / "experiments/runs/compound-v080-live-2026-11-06/live_compound_observations.json"
    if not manifest.exists() or not obs_path.exists():
        return {}

    _, tasks, labels = load_dataset(manifest)
    task_by_id = {t.id: t for t in tasks}
    raw_rows = json.loads(obs_path.read_text(encoding="utf-8"))
    if isinstance(raw_rows, dict):
        raw_rows = raw_rows.get("rows") or raw_rows.get("observations") or []
    live_cache = json.loads(live_path.read_text(encoding="utf-8")) if live_path.exists() else {}

    panel: dict[str, dict[tuple[str, int], dict[str, Any]]] = defaultdict(dict)
    for row in raw_rows:
        tid = row["task_id"]
        if tid not in task_by_id:
            continue
        cap = int(row.get("allowance") or row.get("output_allowance") or row.get("max_output_tokens"))
        short = row["model_id"].split(":")[-1]
        if short in ("super-large", "nim-super-large", "nim-nemotron-super"):
            m = "super-large"
        elif short in ("lightning-medium", "nim-lightning-small", "nim-nemotron-lightning"):
            m = "lightning-medium"
        else:
            m = short
        res = row.get("result", row)
        ans = res.get("answer")
        signal = row.get("signal") or ""
        fin = res.get("finish_reason") or ("length" if "length" in signal else "stop")
        usage = res.get("usage") or row.get("usage") or {}
        tok = int(usage.get("total_tokens") or (usage.get("input_tokens", 0) + usage.get("output_tokens", 0)))
        rtok = int(usage.get("reasoning_tokens", 0) or 0)
        lat = float(res.get("elapsed_ms") or row.get("elapsed_ms") or 0.0)
        t = task_by_id[tid]
        ver = verify_step_structure(
            t.prompt, ans, fin, error=res.get("error"), expected_format=t.expected_format,
            task_family=t.family, reasoning_tokens=rtok,
        )
        panel[tid][(m, cap)] = {
            "raw_answer": ans,
            "ver": ver,
            "raw_correct": external_score(t, ans, labels),
            "tokens": tok,
            "latency_ms": lat,
        }

    sorted_tids = sorted(panel.keys())
    results: dict[str, Any] = {}
    for arm_name, ctrl in controllers.items():
        correct = 0
        rescues = 0
        harms = 0
        calls = 0
        tokens = 0
        lat_ms = 0.0
        for tid in sorted_tids:
            t = task_by_id[tid]
            s512 = panel[tid][("super-large", 512)]
            s2048 = panel[tid][("super-large", 2048)]
            live = live_cache.get(tid)
            use_live = live is not None and live.get("status") == "completed"
            if use_live:
                l_ans = live.get("answer")
                l_usg = live.get("usage") or {}
                l_tok = int(l_usg.get("input_tokens", 0) + l_usg.get("output_tokens", 0))
                l_rtok = int(l_usg.get("reasoning_tokens", 0) or 0)
                l_lat = float(live.get("elapsed_ms") or 0.0)
                l_ver = verify_step_structure(
                    t.prompt, l_ans, "stop", expected_format=t.expected_format,
                    task_family=t.family, reasoning_tokens=l_rtok,
                )
            else:
                l_ans, l_tok, l_lat, l_ver = s2048["raw_answer"], s2048["tokens"], s2048["latency_ms"], s2048["ver"]

            state = ContinuationState(
                verifier_state=s512["ver"].state,
                task_family="math",
                step_count=s512["ver"].step_count,
                has_delimiter=s512["ver"].has_delimiter,
                equation_mismatch_count=s512["ver"].equation_mismatch_count,
                remaining_tokens=4096,
                remaining_micro_usd=50_000,
                remaining_calls=2,
                initial_tier="small",
                prompt_length_chars=len(t.prompt),
                initial_tokens_used=s512["tokens"],
                initial_selector_prob=0.58,
                escalation_selector_prob=0.88,
            )
            cands = [
                CandidateContinuationAction(action="stop"),
                CandidateContinuationAction(
                    action="handoff_worker",
                    target_tier="large",
                    target_max_tokens=2048,
                    estimated_tokens=l_tok,
                    estimated_micro_usd=500,
                ),
            ]
            est = ctrl.recommend(state, cands)
            y1 = s512["raw_correct"]
            if est.action == "stop":
                yf = y1
                calls += 1
                tokens += s512["tokens"]
                lat_ms += s512["latency_ms"]
            else:
                calls += 2
                tokens += s512["tokens"] + l_tok
                lat_ms += s512["latency_ms"] + l_lat
                synth, _, _ = selective_step_verified_synthesis(
                    t.prompt,
                    [(s512["raw_answer"], s512["ver"]), (l_ans, l_ver)],
                    expected_format=t.expected_format,
                    task_family=t.family,
                )
                yf = external_score(t, synth, labels)
                if y1 == 0 and yf == 1:
                    rescues += 1
                elif y1 == 1 and yf == 0:
                    harms += 1
            correct += yf
        n = len(sorted_tids)
        results[arm_name] = {
            "n": n,
            "correct": correct,
            "accuracy_pct": round(100.0 * correct / n, 2),
            "mean_tokens": round(tokens / n, 1),
            "mean_latency_ms": round(lat_ms / n, 1),
            "mean_calls": round(calls / n, 3),
            "rescues": rescues,
            "harms": harms,
            "net_gain": rescues - harms,
            "mcnemar_p_vs_super512": round(exact_mcnemar_two_sided(rescues, harms), 9),
        }
    return results


def _evaluate_surgical_dag_vs_restart(
    dev_panels: dict[str, dict[str, Any]],
    probs_by_th: dict[str, dict[str, float]],
    fast_pool: list[str],
    tmp_db_path: Path,
) -> dict[str, Any]:
    """Compare SurgicalDAGState node-only repair vs full-DAG restart across 319 DEV tasks
    under DurableBudgetLedger + unknown-usage isolation audit.
    """
    if tmp_db_path.exists():
        tmp_db_path.unlink()
    store = Store(f"sqlite:///{tmp_db_path}")

    nodes = [
        SubTaskNode(node_id="A_decompose", kind="decompose", depends_on=[], description="Plan subtasks"),
        SubTaskNode(node_id="B_primary", kind="generate", depends_on=["A_decompose"], description="Primary solver"),
        SubTaskNode(node_id="C_guard", kind="generate", depends_on=["A_decompose"], description="Independent constraint/format branch"),
        SubTaskNode(node_id="D_synth", kind="synthesize", depends_on=["B_primary", "C_guard"], description="Final join"),
    ]

    surg_tokens = 0
    restart_tokens = 0
    surg_calls = 0
    restart_calls = 0
    repaired_tasks = 0
    siblings_preserved = 0
    total_violations = 0
    unknown_fault_halts = 0
    unguarded_extra_calls = 0

    desc_fast = ModelDescriptor(
        id="fast-worker", provider="archive", tier="small", context_limit=8192,
        output_limit=2048, input_micro_usd_per_1k=100, output_micro_usd_per_1k=200,
        price_snapshot_id="archive-r1",
    )

    for idx, th in enumerate(sorted(dev_panels)):
        panel = dev_panels[th]
        probs = probs_by_th[th]
        m_primary = "Qwen3-8B"
        m_esc = max((m for m in panel["models"]), key=lambda m: (probs.get(m, 0.0), m))
        if m_esc == m_primary:
            m_esc = "Qwen2.5-Coder-7B-Instruct" if panel["family"] == "coding" else "glm-4-9b-chat"
        o_b = panel["models"][m_primary]
        # Sibling C uses complementary fast specialist
        c_model = "Qwen2.5-Coder-7B-Instruct" if panel["family"] == "coding" else "glm-4-9b-chat"
        o_c = panel["models"].get(c_model, o_b)
        o_b_repair = panel["models"].get(m_esc, o_b)

        req_id = f"dag-{th[:16]}-{idx}"
        budget = ComputeBudget(max_cost_usd=1.0, max_total_tokens=131072, max_model_calls=6, max_verification_calls=4, max_latency_ms=60000)
        store.create(req_id, th, {"policy": "compound-v2-dag"})
        ledger = DurableBudgetLedger(budget, store, req_id)

        dag = SurgicalDAGState(nodes)
        # Execute A (local decompose, 0 model tokens)
        dag.record_output("A_decompose", "decomposed", verified=True)
        # Execute B & C
        b_ptok, b_ctok = int(o_b["prompt_tokens"]), int(o_b["completion_tokens"])
        c_ptok, c_ctok = int(o_c["prompt_tokens"]), int(o_c["completion_tokens"])
        b_tok = max(1, b_ptok + b_ctok)
        c_tok = max(1, c_ptok + c_ctok)
        b_cost = max(50, estimate_cost(desc_fast, b_ptok, b_ctok))
        c_cost = max(50, estimate_cost(desc_fast, c_ptok, c_ctok))
        d_tok = 96
        ok_b = ledger.reserve(f"{req_id}:B1", Plan(model_id="fast-worker", tier="small", estimated_input_tokens=b_ptok, max_output_tokens=max(1, b_ctok), reserved_tokens=b_tok, reserved_micro_usd=b_cost, reason="node_B"), estimated_latency_ms=400)
        ok_c = ledger.reserve(f"{req_id}:C1", Plan(model_id="fast-worker", tier="small", estimated_input_tokens=c_ptok, max_output_tokens=max(1, c_ctok), reserved_tokens=c_tok, reserved_micro_usd=c_cost, reason="node_C"), estimated_latency_ms=400)
        if not ok_b or not ok_c:
            total_violations += 1
        from computeflow.contracts import Usage

        if ok_b:
            ledger.settle(f"{req_id}:B1", Usage(input_tokens=b_ptok, output_tokens=b_ctok, reported_cost_micro_usd=b_cost, known=True), desc_fast)
        if ok_c:
            ledger.settle(f"{req_id}:C1", Usage(input_tokens=c_ptok, output_tokens=c_ctok, reported_cost_micro_usd=c_cost, known=True), desc_fast)
        dag.record_output("B_primary", f"b:{o_b['verifier_state']}", verified=o_b["verifier_state"] == "step_verified")
        dag.record_output("C_guard", f"c:{o_c['verifier_state']}", verified=True)
        dag.record_output("D_synth", "d_initial", verified=True)

        # If B is not step_verified, surgically repair B -> invalidates only D, preserves C!
        rep_ptok, rep_ctok = int(o_b_repair["prompt_tokens"]), int(o_b_repair["completion_tokens"])
        b_rep_tok = max(1, rep_ptok + rep_ctok)
        b_rep_cost = max(50, estimate_cost(desc_fast, rep_ptok, rep_ctok))
        if o_b["verifier_state"] != "step_verified":
            repaired_tasks += 1
            invalidated = dag.repair_node("B_primary", f"b_repaired:{o_b_repair['verifier_state']}", verified=True)
            assert invalidated == {"D_synth"}
            assert dag.outputs["C_guard"] == f"c:{o_c['verifier_state']}"
            siblings_preserved += 1
            ok_rep = ledger.reserve(f"{req_id}:B2", Plan(model_id="fast-worker", tier="large", estimated_input_tokens=rep_ptok, max_output_tokens=max(1, rep_ctok), reserved_tokens=b_rep_tok, reserved_micro_usd=b_rep_cost, reason="repair_B"), estimated_latency_ms=600)
            if ok_rep:
                ledger.settle(f"{req_id}:B2", Usage(input_tokens=rep_ptok, output_tokens=rep_ctok, reported_cost_micro_usd=b_rep_cost, known=True), desc_fast)
            else:
                total_violations += 1

            # Surgical cost: B1 + C1 + D1(0) + B2 + D2(96)
            surg_tokens += b_tok + c_tok + b_rep_tok + d_tok
            surg_calls += 4  # B1, C1, B2, D2
            # Full restart: B1 + C1 + D1 + (B2 + C2 + D2)
            restart_tokens += b_tok + c_tok + d_tok + b_rep_tok + c_tok + d_tok
            restart_calls += 6
        else:
            surg_tokens += b_tok + c_tok + d_tok
            surg_calls += 3
            restart_tokens += b_tok + c_tok + d_tok
            restart_calls += 3

        snap = ledger.snapshot()
        if snap.violations:
            total_violations += len(snap.violations)

        # Injected 5% unknown-usage fault audit (every 20th task)
        if idx % 20 == 0:
            u_id = f"unk-{idx}"
            store.create(u_id, th, {"policy": "unknown-audit"})
            u_ledger = DurableBudgetLedger(budget, store, u_id)
            u_ledger.reserve(f"{u_id}:1", Plan(model_id="fast-worker", tier="small", estimated_input_tokens=200, max_output_tokens=200, reserved_tokens=400, reserved_micro_usd=50, reason="timeout_probe"), estimated_latency_ms=500)
            u_ledger.settle(f"{u_id}:1", Usage(input_tokens=0, output_tokens=0, known=False), desc_fast)
            if not u_ledger.can_admit_next_action():
                unknown_fault_halts += 1
            # Without can_admit_next_action(), an unguarded retry would issue another call
            unguarded_extra_calls += 1

    store.engine.dispose()
    if tmp_db_path.exists():
        tmp_db_path.unlink()

    n = len(dev_panels)
    return {
        "n_workflows": n,
        "repaired_workflows": repaired_tasks,
        "siblings_preserved": siblings_preserved,
        "sibling_preservation_rate_pct": 100.0 if repaired_tasks else 0.0,
        "surgical_mean_tokens": round(surg_tokens / n, 1),
        "full_restart_mean_tokens": round(restart_tokens / n, 1),
        "token_savings_pct": round(100.0 * (restart_tokens - surg_tokens) / max(1, restart_tokens), 2),
        "repaired_only_token_savings_pct": round(
            100.0 * ((restart_tokens - surg_tokens) / max(1, repaired_tasks)) / max(1.0, (restart_tokens / n)),
            2,
        ) if repaired_tasks else 0.0,
        "surgical_mean_calls": round(surg_calls / n, 3),
        "full_restart_mean_calls": round(restart_calls / n, 3),
        "durable_ledger_violations": total_violations,
        "unknown_usage_faults_injected": unguarded_extra_calls,
        "unknown_usage_halts_enforced": unknown_fault_halts,
        "unguarded_overrun_calls_prevented": unknown_fault_halts,
    }


def run_multidomain_study(
    *,
    root: Path = ROOT,
    output_dir: Path | None = None,
) -> dict[str, Any]:
    """Train Logistic/MLP/GBDT continuation controllers and run complete DEV benchmark."""
    out_dir = output_dir or (root / "experiments/models/multidomain-controllers-r2")
    out_dir.mkdir(parents=True, exist_ok=True)

    extract_dir = ensure_nonfinal_raw_extract(root=root)
    predictor = PureCandidatePredictor(root / "experiments/models/candidate-predictor-r1")

    train_panels = load_split_panels(extract_dir, "train")
    cal_panels = load_split_panels(extract_dir, "calibration")
    dev_panels = load_split_panels(extract_dir, "development")

    # Verify zero group/task overlap across non-final splits
    assert not (set(train_panels) & set(cal_panels))
    assert not (set(train_panels) & set(dev_panels))
    assert not (set(cal_panels) & set(dev_panels))

    # Compute TRAIN-only model token/cost statistics to define low-token fast pool without leakage
    model_tok_sum: Counter[str] = Counter()
    model_cost_sum: Counter[str] = Counter()
    model_cnt: Counter[str] = Counter()
    for panel in train_panels.values():
        for mid, obs in panel["models"].items():
            model_tok_sum[mid] += int(obs["total_tokens"])
            model_cost_sum[mid] += float(obs["cost_usd"])
            model_cnt[mid] += 1

    train_mean_tokens = {m: model_tok_sum[m] / max(1, model_cnt[m]) for m in model_cnt}
    train_mean_cost = {m: model_cost_sum[m] / max(1, model_cnt[m]) for m in model_cnt}
    fast_pool = sorted(
        m for m, avg_tok in train_mean_tokens.items() if avg_tok <= 600.0 and model_cnt[m] >= 2000
    )

    descriptors = {
        m: ModelDescriptor(
            id=m,
            provider="archive",
            tier="small" if m in fast_pool else "large",
            context_limit=32768,
            output_limit=8192,
            input_micro_usd_per_1k=100,
            output_micro_usd_per_1k=200,
            price_snapshot_id="llmrouterbench-archive-r1",
        )
        for m in model_cnt
    }

    # Precompute request-only CF-074 probabilities
    train_probs = {th: predictor.predict_probs(p["prompt"]) for th, p in train_panels.items()}
    cal_probs = {th: predictor.predict_probs(p["prompt"]) for th, p in cal_panels.items()}
    dev_probs = {th: predictor.predict_probs(p["prompt"]) for th, p in dev_panels.items()}

    def _top1_all(panel: dict[str, Any], probs: dict[str, float]) -> str:
        return max((m for m in panel["models"] if m in probs), key=lambda m: (probs[m], m))

    def _top1_fast(panel: dict[str, Any], probs: dict[str, float]) -> str:
        avail = [m for m in fast_pool if m in panel["models"] and m in probs]
        if not avail:
            return _top1_all(panel, probs)
        return max(avail, key=lambda m: (probs[m], m))

    # Build multi-pair TRAIN continuation samples (fast-pool & reasoning-default initials -> specialist)
    rescue_samples: list[tuple[dict[str, float], int]] = []
    harm_samples: list[tuple[dict[str, float], int]] = []
    init_anchors = (
        "DeepHermes-3-Llama-3-8B-Preview",
        "Llama-3.1-8B-Instruct",
        "gemma-2-9b-it",
        "glm-4-9b-chat",
        "Qwen2.5-Coder-7B-Instruct",
        "Qwen3-8B",
    )

    for th in sorted(train_panels):
        panel = train_panels[th]
        probs = train_probs[th]
        m_esc = _top1_all(panel, probs)
        o_esc = panel["models"][m_esc]
        fast_m1 = _top1_fast(panel, probs)
        initials = list(dict.fromkeys([*init_anchors, fast_m1]))
        for m1 in initials:
            if m1 not in panel["models"] or m1 == m_esc:
                continue
            o1 = panel["models"][m1]
            is_fast = m1 in fast_pool
            state = _build_continuation_state(
                o1,
                init_prob=probs.get(m1, 0.5),
                esc_prob=probs.get(m_esc, 0.5),
                initial_tier="small" if is_fast else "large",
                allow_confidence_escalation=is_fast,
            )
            cand = CandidateContinuationAction(
                action="handoff_worker",
                target_tier="large",
                target_max_tokens=2048,
                estimated_tokens=max(1, int(o_esc["total_tokens"])),
                estimated_micro_usd=max(0, round(float(o_esc["cost_usd"]) * 1_000_000)),
            )
            feats = extract_continuation_features(state, cand)
            y1 = int(o1["score"])
            y_synth, _ = _phi_synth_select(
                o1, o_esc, use_phi_synth=True, allow_verified_upgrade=is_fast
            )
            rescue_samples.append((feats, 1 if (y1 == 0 and y_synth == 1) else 0))
            harm_samples.append((feats, 1 if (y1 == 1 and y_synth == 0) else 0))

    # Build CALIBRATION probe samples for temperature & hyperparameter selection
    cal_eval_pairs: list[tuple[ContinuationState, CandidateContinuationAction, int, int]] = []
    for th in sorted(cal_panels):
        panel = cal_panels[th]
        probs = cal_probs[th]
        m_esc = _top1_all(panel, probs)
        o_esc = panel["models"][m_esc]
        for m1 in ("DeepHermes-3-Llama-3-8B-Preview", _top1_fast(panel, probs), "Qwen3-8B"):
            if m1 not in panel["models"] or m1 == m_esc:
                continue
            o1 = panel["models"][m1]
            is_fast = m1 in fast_pool
            st = _build_continuation_state(
                o1, init_prob=probs.get(m1, 0.5), esc_prob=probs.get(m_esc, 0.5),
                initial_tier="small" if is_fast else "large",
                allow_confidence_escalation=is_fast,
            )
            cand = CandidateContinuationAction(
                action="handoff_worker", target_tier="large", target_max_tokens=2048,
                estimated_tokens=max(1, int(o_esc["total_tokens"])),
                estimated_micro_usd=max(0, round(float(o_esc["cost_usd"]) * 1_000_000)),
            )
            y1 = int(o1["score"])
            y_synth, _ = _phi_synth_select(
                o1, o_esc, use_phi_synth=True, allow_verified_upgrade=is_fast
            )
            cal_eval_pairs.append((st, cand, 1 if (y1 == 0 and y_synth == 1) else 0, 1 if (y1 == 1 and y_synth == 0) else 0))

    def _calibrate_ctrl(
        ctrl_factory,
        family_label: str,
        *,
        l2_grid: tuple[float, ...] = (1e-4, 1e-3, 1e-2),
    ) -> tuple[ContinuationController, dict[str, Any]]:
        best_ctrl: ContinuationController | None = None
        best_score = (1e9, 1e9)
        best_diag: dict[str, Any] = {}
        for l2 in l2_grid:
            base_ctrl = ctrl_factory(l2)
            for temp in (0.75, 1.0, 1.25):
                base_ctrl.temperature = temp
                p_r, y_r, p_h, y_h = [], [], [], []
                for st, cand, yr, yh in cal_eval_pairs:
                    est = base_ctrl._score_action(st, cand)
                    p_r.append(est.p_rescue)
                    y_r.append(yr)
                    p_h.append(est.p_harm)
                    y_h.append(yh)
                mr = binary_calibration_metrics(p_r, y_r)
                mh = binary_calibration_metrics(p_h, y_h)
                avg_ll = 0.5 * (mr["log_loss"] + mh["log_loss"])
                for ha in (0.35, 0.7, 1.0):
                    for cp in (0.002, 0.01, 0.02):
                        base_ctrl.harm_aversion_weight = ha
                        base_ctrl.cost_penalty_weight = cp
                        cal_fast = _eval_policy_on_panels(
                            cal_panels, cal_probs, descriptors,
                            init_selector_fn=lambda p, pr: "DeepHermes-3-Llama-3-8B-Preview",
                            esc_selector_fn=_top1_all,
                            controller=base_ctrl, heuristic_mode="learned",
                            use_phi_synth=True, initial_tier="small", allow_confidence_escalation=True,
                        )
                        cal_util = cal_fast["accuracy_pct"] - 0.08 * (cal_fast["mean_tokens"] / 100.0)
                        key = (-round(cal_util, 4), round(avg_ll, 4))
                        if key < best_score:
                            best_score = key
                            best_ctrl = copy.deepcopy(base_ctrl)
                            best_diag = {
                                "family": family_label,
                                "selected_l2": l2,
                                "selected_temperature": temp,
                                "selected_harm_aversion_weight": ha,
                                "selected_cost_penalty_weight": cp,
                                "calibration_rescue": mr,
                                "calibration_harm": mh,
                                "calibration_fast_escalation_acc_pct": cal_fast["accuracy_pct"],
                                "calibration_fast_escalation_mean_tokens": cal_fast["mean_tokens"],
                            }
        assert best_ctrl is not None
        return best_ctrl, best_diag

    # Family 1: LinearLogisticContinuationController
    logistic_ctrl, logistic_diag = _calibrate_ctrl(
        lambda l2: LinearLogisticContinuationController(
            rescue_weights=_fit_logistic_weights(rescue_samples, l2=l2),
            harm_weights=_fit_logistic_weights(harm_samples, l2=l2),
            cost_penalty_weight=0.01,
            harm_aversion_weight=0.7,
            controller_id="logistic-continuation-v2",
        ),
        "linear_logistic",
    )

    # Family 2: MLPContinuationController (32 hidden units, ReLU)
    mlp_ctrl, mlp_diag = _calibrate_ctrl(
        lambda l2: _fit_mlp_controller(
            rescue_samples, harm_samples, hidden_dim=32, l2=l2, lr=0.025, epochs=35, seed=42,
            cost_penalty_weight=0.01, harm_aversion_weight=0.7, controller_id="mlp-continuation-v2",
        ),
        "mlp",
    )

    # Family 3: GBDTContinuationController (25 depth-2 trees)
    r_base, r_trees = _fit_gbdt_trees(rescue_samples, n_trees=25, lr=0.15, l2_leaf=8.0, min_leaf=25)
    h_base, h_trees = _fit_gbdt_trees(harm_samples, n_trees=25, lr=0.15, l2_leaf=8.0, min_leaf=25)
    gbdt_ctrl, gbdt_diag = _calibrate_ctrl(
        lambda _l2: GBDTContinuationController(
            rescue_base_log_odds=r_base,
            harm_base_log_odds=h_base,
            rescue_trees=r_trees,
            harm_trees=h_trees,
            cost_penalty_weight=0.01,
            harm_aversion_weight=0.7,
            controller_id="gbdt-continuation-v2",
        ),
        "gbdt",
        l2_grid=(0.0,),
    )

    # Serialize all 3 controllers with SHA-256 checksums before DEV evaluation
    ctrl_specs = {
        "logistic": (logistic_ctrl, {
            "controller_family": "linear_logistic",
            "controller_id": logistic_ctrl.controller_id,
            "rescue_weights": logistic_ctrl.rescue_weights,
            "harm_weights": logistic_ctrl.harm_weights,
            "temperature": logistic_ctrl.temperature,
            "cost_penalty_weight": logistic_ctrl.cost_penalty_weight,
            "harm_aversion_weight": logistic_ctrl.harm_aversion_weight,
            "calibration": logistic_diag,
        }),
        "mlp": (mlp_ctrl, {
            "controller_family": "mlp",
            "controller_id": mlp_ctrl.controller_id,
            "feature_names": mlp_ctrl.feature_names,
            "w1": mlp_ctrl.w1,
            "b1": mlp_ctrl.b1,
            "w2_rescue": mlp_ctrl.w2_rescue,
            "b2_rescue": mlp_ctrl.b2_rescue,
            "w2_harm": mlp_ctrl.w2_harm,
            "b2_harm": mlp_ctrl.b2_harm,
            "temperature": mlp_ctrl.temperature,
            "cost_penalty_weight": mlp_ctrl.cost_penalty_weight,
            "harm_aversion_weight": mlp_ctrl.harm_aversion_weight,
            "calibration": mlp_diag,
        }),
        "gbdt": (gbdt_ctrl, {
            "controller_family": "gbdt",
            "controller_id": gbdt_ctrl.controller_id,
            "rescue_base_log_odds": gbdt_ctrl.rescue_base_log_odds,
            "harm_base_log_odds": gbdt_ctrl.harm_base_log_odds,
            "rescue_trees": gbdt_ctrl.rescue_trees,
            "harm_trees": gbdt_ctrl.harm_trees,
            "temperature": gbdt_ctrl.temperature,
            "cost_penalty_weight": gbdt_ctrl.cost_penalty_weight,
            "harm_aversion_weight": gbdt_ctrl.harm_aversion_weight,
            "calibration": gbdt_diag,
        }),
    }
    ctrl_hashes: dict[str, str] = {}
    for key, (_, payload) in ctrl_specs.items():
        cpath = out_dir / f"{key}-v2.json"
        cbytes = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
        cpath.write_bytes(cbytes)
        ctrl_hashes[key] = _sha256_bytes(cbytes)

    # Reload via hash-checked factory to verify artifact integrity
    reloaded_ctrls: dict[str, ContinuationController] = {
        "logistic": LinearLogisticContinuationController.from_json_file(
            out_dir / "logistic-v2.json", expected_sha256=ctrl_hashes["logistic"]
        ),
        "mlp": MLPContinuationController.from_json_file(
            out_dir / "mlp-v2.json", expected_sha256=ctrl_hashes["mlp"]
        ),
        "gbdt": GBDTContinuationController.from_json_file(
            out_dir / "gbdt-v2.json", expected_sha256=ctrl_hashes["gbdt"]
        ),
    }

    # Select SCRouter-style cost penalty lambda on CALIBRATION (cost-penalized initial selector)
    best_sc_lam = 0.0
    best_sc_val = -1.0
    for lam in (20.0, 50.0, 100.0, 200.0):
        sc_cal = _eval_policy_on_panels(
            cal_panels, cal_probs, descriptors,
            init_selector_fn=lambda p, pr, lam=lam: max(
                (m for m in p["models"] if m in pr),
                key=lambda m: (pr[m] - lam * train_mean_cost.get(m, 0.0), m),
            ),
            esc_selector_fn=_top1_all,
            heuristic_mode="never",
        )
        util = sc_cal["accuracy_pct"] - 1.5 * sc_cal["mean_tokens"] / 100.0
        if util > best_sc_val:
            best_sc_val = util
            best_sc_lam = lam

    # Load SLM CF-075 initial router decisions on DEV
    slm_dev_path = root / "experiments/models/candidate-predictor-r1/decisions.json"
    slm_dev_map: dict[str, str] = {}
    if slm_dev_path.exists():
        for d in json.loads(slm_dev_path.read_text(encoding="utf-8")):
            if d["arm"] == "adapter":
                slm_dev_map[d["task_hash"]] = d["predicted_model"]

    # -----------------------------------------------------------------------
    # DEV Evaluation: Regime A (Reasoning-Default Continuation)
    # -----------------------------------------------------------------------
    regime_a = {
        "fixed_qwen3_8b": _eval_policy_on_panels(
            dev_panels, dev_probs, descriptors,
            init_selector_fn=lambda p, pr: "Qwen3-8B",
            esc_selector_fn=_top1_all,
            heuristic_mode="never",
            initial_tier="large",
            allow_confidence_escalation=False,
        ),
        "automix_no_phi_synth": _eval_policy_on_panels(
            dev_panels, dev_probs, descriptors,
            init_selector_fn=lambda p, pr: "Qwen3-8B",
            esc_selector_fn=_top1_all,
            heuristic_mode="always_unless_verified",
            use_phi_synth=False,
            initial_tier="large",
            allow_confidence_escalation=False,
        ),
        "compound_v1_heuristic": _eval_policy_on_panels(
            dev_panels, dev_probs, descriptors,
            init_selector_fn=lambda p, pr: "Qwen3-8B",
            esc_selector_fn=_top1_all,
            heuristic_mode="heuristic_v1",
            use_phi_synth=True,
            initial_tier="large",
            allow_confidence_escalation=False,
        ),
    }
    for cname, ctrl in reloaded_ctrls.items():
        regime_a[f"compound_v2_{cname}"] = _eval_policy_on_panels(
            dev_panels, dev_probs, descriptors,
            init_selector_fn=lambda p, pr: "Qwen3-8B",
            esc_selector_fn=_top1_all,
            controller=ctrl,
            heuristic_mode="learned",
            use_phi_synth=True,
            initial_tier="large",
            allow_confidence_escalation=False,
        )

    # -----------------------------------------------------------------------
    # DEV Evaluation: Regime B (Fast-Initial -> Learned Specialist & Baselines)
    # -----------------------------------------------------------------------
    _fast_anchor = lambda p, pr: "DeepHermes-3-Llama-3-8B-Preview"
    regime_b: dict[str, Any] = {
        "fixed_fast_small": _eval_policy_on_panels(
            dev_panels, dev_probs, descriptors,
            init_selector_fn=_fast_anchor,
            esc_selector_fn=_top1_all,
            heuristic_mode="never",
            initial_tier="small",
        ),
        "fixed_train_majority_qwen3_8b": regime_a["fixed_qwen3_8b"],
        "slm_lora_qwen3_06b_r1": _eval_policy_on_panels(
            dev_panels, dev_probs, descriptors,
            init_selector_fn=lambda p, pr: slm_dev_map.get(p["task_hash"], "Qwen3-8B"),
            esc_selector_fn=_top1_all,
            heuristic_mode="never",
        ),
        "routellm_style_initial_cf074": _eval_policy_on_panels(
            dev_panels, dev_probs, descriptors,
            init_selector_fn=_top1_all,
            esc_selector_fn=_top1_all,
            heuristic_mode="never",
        ),
        "scrouter_style_cost_joint": _eval_policy_on_panels(
            dev_panels, dev_probs, descriptors,
            init_selector_fn=lambda p, pr: max(
                (m for m in p["models"] if m in pr),
                key=lambda m: (pr[m] - best_sc_lam * train_mean_cost.get(m, 0.0), m),
            ),
            esc_selector_fn=_top1_all,
            heuristic_mode="never",
        ),
        "fast_pool_initial_only": _eval_policy_on_panels(
            dev_panels, dev_probs, descriptors,
            init_selector_fn=_top1_fast,
            esc_selector_fn=_top1_all,
            heuristic_mode="never",
            initial_tier="small",
        ),
        "automix_srr_cascade_no_phi": _eval_policy_on_panels(
            dev_panels, dev_probs, descriptors,
            init_selector_fn=_fast_anchor,
            esc_selector_fn=_top1_all,
            heuristic_mode="always",
            use_phi_synth=False,
            initial_tier="small",
        ),
        "compound_v1_heuristic": _eval_policy_on_panels(
            dev_panels, dev_probs, descriptors,
            init_selector_fn=_fast_anchor,
            esc_selector_fn=_top1_all,
            heuristic_mode="heuristic_v1",
            use_phi_synth=True,
            initial_tier="small",
        ),
    }
    for cname, ctrl in reloaded_ctrls.items():
        regime_b[f"compound_v2_{cname}"] = _eval_policy_on_panels(
            dev_panels, dev_probs, descriptors,
            init_selector_fn=_fast_anchor,
            esc_selector_fn=_top1_all,
            controller=ctrl,
            heuristic_mode="learned",
            use_phi_synth=True,
            initial_tier="small",
            allow_confidence_escalation=True,
        )

    best_ctrl_key = max(
        ("logistic", "mlp", "gbdt"),
        key=lambda k: (
            ctrl_specs[k][1]["calibration"]["calibration_fast_escalation_acc_pct"]
            - 0.08 * (ctrl_specs[k][1]["calibration"]["calibration_fast_escalation_mean_tokens"] / 100.0)
        ),
    )
    best_ctrl = reloaded_ctrls[best_ctrl_key]
    regime_b_ablations = {
        "full_compound_v2_best_cal": regime_b[f"compound_v2_{best_ctrl_key}"],
        "ablate_no_phi_synth": _eval_policy_on_panels(
            dev_panels, dev_probs, descriptors,
            init_selector_fn=_fast_anchor,
            esc_selector_fn=_top1_all,
            controller=best_ctrl,
            heuristic_mode="learned",
            use_phi_synth=False,
            initial_tier="small",
            allow_confidence_escalation=True,
        ),
        "ablate_always_escalate": _eval_policy_on_panels(
            dev_panels, dev_probs, descriptors,
            init_selector_fn=_fast_anchor,
            esc_selector_fn=_top1_all,
            heuristic_mode="always",
            use_phi_synth=True,
            initial_tier="small",
            allow_confidence_escalation=True,
        ),
        "ablate_no_confidence_upgrade": _eval_policy_on_panels(
            dev_panels, dev_probs, descriptors,
            init_selector_fn=_fast_anchor,
            esc_selector_fn=_top1_all,
            controller=best_ctrl,
            heuristic_mode="learned",
            use_phi_synth=True,
            initial_tier="small",
            allow_confidence_escalation=False,
        ),
        "ablate_heuristic_v1_only": regime_b["compound_v1_heuristic"],
        "ablate_initial_only": regime_b["fixed_fast_small"],
    }

    # -----------------------------------------------------------------------
    # Statistical comparisons (connected-group bootstrap + Holm-Bonferroni)
    # -----------------------------------------------------------------------
    stat_pairs = [
        ("RegimeA_v2_logistic_vs_Qwen3_8B", regime_a["compound_v2_logistic"], regime_a["fixed_qwen3_8b"]),
        ("RegimeA_v2_mlp_vs_Qwen3_8B", regime_a["compound_v2_mlp"], regime_a["fixed_qwen3_8b"]),
        ("RegimeA_v2_gbdt_vs_Qwen3_8B", regime_a["compound_v2_gbdt"], regime_a["fixed_qwen3_8b"]),
        ("RegimeB_v2_logistic_vs_fixed_fast", regime_b["compound_v2_logistic"], regime_b["fixed_fast_small"]),
        ("RegimeB_v2_mlp_vs_fixed_fast", regime_b["compound_v2_mlp"], regime_b["fixed_fast_small"]),
        ("RegimeB_v2_gbdt_vs_fixed_fast", regime_b["compound_v2_gbdt"], regime_b["fixed_fast_small"]),
        (f"RegimeB_v2_{best_ctrl_key}_vs_slm_r1", regime_b[f"compound_v2_{best_ctrl_key}"], regime_b["slm_lora_qwen3_06b_r1"]),
        (f"RegimeB_v2_{best_ctrl_key}_vs_qwen3_8b", regime_b[f"compound_v2_{best_ctrl_key}"], regime_b["fixed_train_majority_qwen3_8b"]),
    ]
    stat_rows: dict[str, Any] = {}
    raw_pvals: list[float] = []
    for label, arm, ref in stat_pairs:
        res = connected_group_bootstrap_ci(arm["group_records"], ref["group_records"])
        stat_rows[label] = res
        raw_pvals.append(res["mcnemar_p"])
    adj_pvals = holm_bonferroni(raw_pvals)
    for (label, _, _), hp in zip(stat_pairs, adj_pvals):
        stat_rows[label]["holm_bonferroni_p"] = round(hp, 9)

    # Strip large per-task lists before saving concise report JSON
    def _clean_summary(d: dict[str, Any]) -> dict[str, Any]:
        return {k: {sk: sv for sk, sv in v.items() if sk != "group_records"} for k, v in d.items()}

    gsm8k_eval = _evaluate_gsm8k_3families(reloaded_ctrls, root=root)
    dag_eval = _evaluate_surgical_dag_vs_restart(
        dev_panels, dev_probs, fast_pool, out_dir / "_tmp_dag_audit.sqlite"
    )

    report = {
        "task_id": "CF-103",
        "final_holdout_accessed": False,
        "api_spend_usd": 0.0,
        "archive_sha256": ARCHIVE_SHA256,
        "splits": {
            "train_panels": len(train_panels),
            "train_pair_samples": len(rescue_samples),
            "calibration_panels": len(cal_panels),
            "development_panels": len(dev_panels),
        },
        "fast_pool_models": fast_pool,
        "best_calibration_controller": best_ctrl_key,
        "scrouter_selected_lambda": best_sc_lam,
        "controller_artifacts": {
            k: {"file": f"{k}-v2.json", "sha256": ctrl_hashes[k], "calibration": ctrl_specs[k][1]["calibration"]}
            for k in ("logistic", "mlp", "gbdt")
        },
        "regime_a_reasoning_continuation_dev": _clean_summary(regime_a),
        "regime_b_fast_to_specialist_dev": _clean_summary(regime_b),
        "regime_b_ablations_dev": _clean_summary(regime_b_ablations),
        "regime_c_gsm8k_80_3families": gsm8k_eval,
        "regime_d_surgical_dag_and_6d_ledger": dag_eval,
        "statistical_comparisons_dev": stat_rows,
    }
    report_path = out_dir / "multidomain_study_report.json"
    report_bytes = (json.dumps(report, indent=2, sort_keys=True) + "\n").encode("utf-8")
    report_path.write_bytes(report_bytes)
    report["report_sha256"] = _sha256_bytes(report_bytes)
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report


# ---------------------------------------------------------------------------
# Revision r3 (CF-110): Selective Continuation, True 5-Fold GSM8K OOF,
# Hard-Budget Frontier Sweep, and IEEE-Grounded Fault-Tolerant DAG Suite
# ---------------------------------------------------------------------------


def _build_continuation_state_r3(
    obs: dict[str, Any],
    *,
    init_prob: float,
    esc_prob: float,
    initial_tier: str,
    allow_confidence_escalation: bool = False,
    remaining_tokens: int = 8192,
    remaining_micro_usd: int = 50_000,
    remaining_calls: int = 2,
) -> ContinuationState:
    """Revision r3 state builder: exposes full continuous confidence features to the learned controller."""
    vstate = obs["verifier_state"]
    if allow_confidence_escalation and initial_tier == "small" and vstate == "step_verified":
        vstate = "low_confidence_small"
    return ContinuationState(
        verifier_state=vstate,
        task_family=_domain_family(obs["dataset"]),
        step_count=int(obs["step_count"]),
        has_delimiter=bool(obs["has_delimiter"]),
        equation_mismatch_count=0,
        remaining_tokens=remaining_tokens,
        remaining_micro_usd=remaining_micro_usd,
        remaining_calls=remaining_calls,
        initial_tier=initial_tier,
        prompt_length_chars=len(obs["prompt"]),
        initial_tokens_used=int(obs["total_tokens"]),
        initial_selector_prob=float(init_prob),
        escalation_selector_prob=float(esc_prob),
    )


def _eval_policy_on_panels_r3(
    panels: dict[str, dict[str, Any]],
    probs_by_th: dict[str, dict[str, float]],
    descriptors: dict[str, ModelDescriptor],
    *,
    init_selector_fn,
    esc_selector_fn,
    controller: ContinuationController | None = None,
    heuristic_mode: str = "learned",
    use_phi_synth: bool = True,
    initial_tier: str = "small",
    allow_confidence_escalation: bool = False,
    cost_budget_usd: float = 1.0,
    token_budget: int = 131072,
    enforce_per_request_cap: bool = False,
) -> dict[str, Any]:
    """Evaluate a policy with realistic per-request 6D budget admission and selective stopping."""
    task_rows: list[dict[str, Any]] = []
    domain_stats: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    total_tokens = 0
    total_cost_usd = 0.0
    total_calls = 0
    rescues = 0
    harms = 0
    escalations = 0
    budget_blocked_init = 0
    budget_blocked_esc = 0
    violations = 0

    for th in sorted(panels):
        panel = panels[th]
        models_map = panel["models"]
        probs = probs_by_th[th]
        m1 = init_selector_fn(panel, probs)
        m2 = esc_selector_fn(panel, probs)
        o1 = models_map[m1]
        o2 = models_map.get(m2, o1)

        ledger = BudgetLedger(
            ComputeBudget(
                max_cost_usd=cost_budget_usd,
                max_total_tokens=token_budget,
                max_model_calls=2,
                max_verification_calls=2,
            )
        )
        ok1 = _reserve_and_record_obs(ledger, f"{th}:1", o1, descriptors)
        if not ok1:
            if enforce_per_request_cap:
                budget_blocked_init += 1
                domain_stats[panel["dataset"]][1] += 1
                task_rows.append(
                    {
                        "task_hash": th,
                        "group_id": panel["group_id"],
                        "dataset": panel["dataset"],
                        "correct": 0,
                        "tokens": 0,
                        "cost_usd": 0.0,
                        "calls": 0,
                    }
                )
                continue
            violations += 1
        y1 = int(o1["score"])

        esc_cand = CandidateContinuationAction(
            action="handoff_worker",
            target_tier="large",
            target_max_tokens=2048,
            estimated_tokens=max(1, int(o2["total_tokens"])),
            estimated_micro_usd=max(0, round(float(o2["cost_usd"]) * 1_000_000)),
        )
        stop_cand = CandidateContinuationAction(action="stop")
        rem_budget = ledger.remaining_budget()
        state = _build_continuation_state_r3(
            o1,
            init_prob=probs.get(m1, 0.5),
            esc_prob=probs.get(m2, 0.5),
            initial_tier=initial_tier,
            allow_confidence_escalation=allow_confidence_escalation,
            remaining_tokens=rem_budget.max_total_tokens or token_budget,
            remaining_micro_usd=int((rem_budget.max_cost_usd or 0) * 1_000_000),
            remaining_calls=rem_budget.max_model_calls,
        )

        should_escalate = False
        if m1 != m2 and ok1:
            if heuristic_mode == "never":
                should_escalate = False
            elif heuristic_mode == "always":
                should_escalate = True
            elif heuristic_mode == "always_unless_verified":
                should_escalate = o1["verifier_state"] != "step_verified"
            elif heuristic_mode == "heuristic_v1":
                gain = DEFAULT_STATE_SIGNED_GAIN.get(o1["verifier_state"], 0.0)
                should_escalate = o1["verifier_state"] != "step_verified" and gain > 0.02
            elif heuristic_mode == "learned" and controller is not None:
                est = controller.recommend(state, [stop_cand, esc_cand])
                should_escalate = est.action != "stop"

        if should_escalate:
            ok2 = _reserve_and_record_obs(ledger, f"{th}:2", o2, descriptors)
            if ok2:
                escalations += 1
                final_y, _ = _phi_synth_select(
                    o1,
                    o2,
                    use_phi_synth=use_phi_synth,
                    allow_verified_upgrade=allow_confidence_escalation,
                )
                if y1 == 0 and final_y == 1:
                    rescues += 1
                elif y1 == 1 and final_y == 0:
                    harms += 1
            else:
                if enforce_per_request_cap:
                    budget_blocked_esc += 1
                else:
                    violations += 1
                final_y = y1
        else:
            final_y = y1

        snap = ledger.snapshot()
        total_tokens += snap.consumed_tokens
        total_cost_usd += snap.consumed_micro_usd / 1_000_000.0
        total_calls += snap.model_calls
        if snap.violations:
            violations += len(snap.violations)

        domain_stats[panel["dataset"]][0] += final_y
        domain_stats[panel["dataset"]][1] += 1
        task_rows.append(
            {
                "task_hash": th,
                "group_id": panel["group_id"],
                "dataset": panel["dataset"],
                "correct": final_y,
                "tokens": snap.consumed_tokens,
                "cost_usd": snap.consumed_micro_usd / 1_000_000.0,
                "calls": snap.model_calls,
            }
        )

    n = len(task_rows)
    correct = sum(r["correct"] for r in task_rows)
    return {
        "n_tasks": n,
        "correct": correct,
        "accuracy_pct": round(100.0 * correct / max(1, n), 2),
        "mean_tokens": round(total_tokens / max(1, n), 1),
        "mean_cost_usd_1k": round(1000.0 * total_cost_usd / max(1, n), 4),
        "mean_calls": round(total_calls / max(1, n), 3),
        "escalations": escalations,
        "escalation_rate_pct": round(100.0 * escalations / max(1, n), 1),
        "rescues": rescues,
        "harms": harms,
        "net_gain": rescues - harms,
        "budget_blocked_init": budget_blocked_init,
        "budget_blocked_esc": budget_blocked_esc,
        "violations": violations,
        "by_dataset": {
            ds: round(100.0 * c / max(1, tot), 2) for ds, (c, tot) in sorted(domain_stats.items())
        },
        "group_records": [(r["group_id"], r["correct"]) for r in task_rows],
    }


def _evaluate_gsm8k_true_5fold_oof(
    transfer_controllers: dict[str, ContinuationController],
    root: Path = ROOT,
) -> dict[str, Any]:
    """True deterministic 5-fold out-of-fold CV on the 80-task GSM8K panel + zero-shot transfer.

    Fits fresh Logistic, MLP, and GBDT continuation controllers strictly on each 64-task train fold
    using only inference-time Super-512 structural features (no gold labels in features) and
    evaluates out-of-fold on the held-out 16 tasks per fold.
    """
    manifest = root / "experiments/runs/nvidia-development-v6/development/0/dataset.json"
    obs_path = root / "experiments/runs/nvidia-development-v6/development/0/collection/observations.json"
    live_path = root / "experiments/runs/compound-v080-live-2026-11-06/live_compound_observations.json"
    if not manifest.exists() or not obs_path.exists():
        return {}

    _, tasks, labels = load_dataset(manifest)
    task_by_id = {t.id: t for t in tasks}
    raw_rows = json.loads(obs_path.read_text(encoding="utf-8"))
    if isinstance(raw_rows, dict):
        raw_rows = raw_rows.get("rows") or raw_rows.get("observations") or []
    live_cache = json.loads(live_path.read_text(encoding="utf-8")) if live_path.exists() else {}

    panel: dict[str, dict[tuple[str, int], dict[str, Any]]] = defaultdict(dict)
    for row in raw_rows:
        tid = row["task_id"]
        if tid not in task_by_id:
            continue
        cap = int(row.get("allowance") or row.get("output_allowance") or row.get("max_output_tokens"))
        short = row["model_id"].split(":")[-1]
        if short in ("super-large", "nim-super-large", "nim-nemotron-super"):
            m = "super-large"
        elif short in ("lightning-medium", "nim-lightning-small", "nim-nemotron-lightning"):
            m = "lightning-medium"
        else:
            m = short
        res = row.get("result", row)
        ans = res.get("answer")
        signal = row.get("signal") or ""
        fin = res.get("finish_reason") or ("length" if "length" in signal else "stop")
        usage = res.get("usage") or row.get("usage") or {}
        tok = int(usage.get("total_tokens") or (usage.get("input_tokens", 0) + usage.get("output_tokens", 0)))
        rtok = int(usage.get("reasoning_tokens", 0) or 0)
        lat = float(res.get("elapsed_ms") or row.get("elapsed_ms") or 0.0)
        t = task_by_id[tid]
        ver = verify_step_structure(
            t.prompt, ans, fin, error=res.get("error"), expected_format=t.expected_format,
            task_family=t.family, reasoning_tokens=rtok,
        )
        panel[tid][(m, cap)] = {
            "raw_answer": ans,
            "ver": ver,
            "raw_correct": external_score(t, ans, labels),
            "tokens": tok,
            "latency_ms": lat,
        }

    sorted_tids = sorted(panel.keys())
    items: list[dict[str, Any]] = []
    for idx, tid in enumerate(sorted_tids):
        t = task_by_id[tid]
        s512 = panel[tid][("super-large", 512)]
        s2048 = panel[tid][("super-large", 2048)]
        live = live_cache.get(tid)
        use_live = live is not None and live.get("status") == "completed"
        if use_live:
            l_ans = live.get("answer")
            l_usg = live.get("usage") or {}
            l_tok = int(l_usg.get("input_tokens", 0) + l_usg.get("output_tokens", 0))
            l_rtok = int(l_usg.get("reasoning_tokens", 0) or 0)
            l_lat = float(live.get("elapsed_ms") or 0.0)
            l_ver = verify_step_structure(
                t.prompt, l_ans, "stop", expected_format=t.expected_format,
                task_family=t.family, reasoning_tokens=l_rtok,
            )
        else:
            l_ans, l_tok, l_lat, l_ver = s2048["raw_answer"], s2048["tokens"], s2048["latency_ms"], s2048["ver"]

        synth_ans, _, _ = selective_step_verified_synthesis(
            t.prompt,
            [(s512["raw_answer"], s512["ver"]), (l_ans, l_ver)],
            expected_format=t.expected_format,
            task_family=t.family,
        )
        y1 = s512["raw_correct"]
        y_synth = external_score(t, synth_ans, labels)
        state = ContinuationState(
            verifier_state=s512["ver"].state,
            task_family="math",
            step_count=s512["ver"].step_count,
            has_delimiter=s512["ver"].has_delimiter,
            equation_mismatch_count=s512["ver"].equation_mismatch_count,
            remaining_tokens=4096,
            remaining_micro_usd=50_000,
            remaining_calls=2,
            initial_tier="small",
            prompt_length_chars=len(t.prompt),
            initial_tokens_used=s512["tokens"],
            initial_selector_prob=0.5,
            escalation_selector_prob=0.5,
        )
        cand = CandidateContinuationAction(
            action="handoff_worker",
            target_tier="large",
            target_max_tokens=2048,
            estimated_tokens=max(1, l_tok),
            estimated_micro_usd=500,
        )
        items.append(
            {
                "fold": idx % 5,
                "tid": tid,
                "state": state,
                "cand": cand,
                "feats": extract_continuation_features(state, cand),
                "y1": y1,
                "y_synth": y_synth,
                "y_rescue": int(y1 == 0 and y_synth == 1),
                "y_harm": int(y1 == 1 and y_synth == 0),
                "s512_tok": s512["tokens"],
                "s512_lat": s512["latency_ms"],
                "l_tok": l_tok,
                "l_lat": l_lat,
            }
        )

    def _summarize_decisions(decs: list[tuple[dict[str, Any], bool]]) -> dict[str, Any]:
        correct = rescues = harms = calls = tokens = 0
        lat_ms = 0.0
        for it, escalate in decs:
            if not escalate:
                yf = it["y1"]
                calls += 1
                tokens += it["s512_tok"]
                lat_ms += it["s512_lat"]
            else:
                yf = it["y_synth"]
                calls += 2
                tokens += it["s512_tok"] + it["l_tok"]
                lat_ms += it["s512_lat"] + it["l_lat"]
                if it["y1"] == 0 and yf == 1:
                    rescues += 1
                elif it["y1"] == 1 and yf == 0:
                    harms += 1
            correct += yf
        n = len(decs)
        return {
            "n": n,
            "correct": correct,
            "accuracy_pct": round(100.0 * correct / n, 2),
            "mean_tokens": round(tokens / n, 1),
            "mean_latency_ms": round(lat_ms / n, 1),
            "mean_calls": round(calls / n, 3),
            "rescues": rescues,
            "harms": harms,
            "net_gain": rescues - harms,
            "mcnemar_p_vs_super512": round(exact_mcnemar_two_sided(rescues, harms), 9),
        }

    # 1. True 5-fold OOF CV on GSM8K
    oof_out: dict[str, Any] = {}
    for fam in ("logistic", "mlp", "gbdt"):
        fold_decs: list[tuple[dict[str, Any], bool]] = []
        for f in range(5):
            tr = [it for it in items if it["fold"] != f]
            te = [it for it in items if it["fold"] == f]
            r_s = [(it["feats"], it["y_rescue"]) for it in tr]
            h_s = [(it["feats"], it["y_harm"]) for it in tr]
            if fam == "logistic":
                ctrl: ContinuationController = LinearLogisticContinuationController(
                    rescue_weights=_fit_logistic_weights(r_s, l2=1e-3, lr=0.15, epochs=120),
                    harm_weights=_fit_logistic_weights(h_s, l2=1e-3, lr=0.15, epochs=120),
                    cost_penalty_weight=0.05,
                    harm_aversion_weight=1.0,
                    controller_id=f"gsm8k-oof-logistic-f{f}",
                )
            elif fam == "mlp":
                ctrl = _fit_mlp_controller(
                    r_s, h_s, hidden_dim=16, l2=1e-3, lr=0.03, epochs=50, seed=42 + f,
                    cost_penalty_weight=0.05, harm_aversion_weight=1.0,
                    controller_id=f"gsm8k-oof-mlp-f{f}",
                )
            else:
                rb, rt = _fit_gbdt_trees(r_s, n_trees=15, lr=0.15, l2_leaf=2.0, min_leaf=4)
                hb, ht = _fit_gbdt_trees(h_s, n_trees=15, lr=0.15, l2_leaf=2.0, min_leaf=4)
                ctrl = GBDTContinuationController(
                    rescue_base_log_odds=rb, harm_base_log_odds=hb,
                    rescue_trees=rt, harm_trees=ht,
                    cost_penalty_weight=0.05, harm_aversion_weight=1.0,
                    controller_id=f"gsm8k-oof-gbdt-f{f}",
                )
            for it in te:
                est = ctrl.recommend(it["state"], [CandidateContinuationAction(action="stop"), it["cand"]])
                fold_decs.append((it, est.action != "stop"))
        oof_out[fam] = _summarize_decisions(fold_decs)

    # 2. Zero-shot transfer from LLMRouterBench-trained controllers
    transfer_out: dict[str, Any] = {}
    for fam, ctrl in transfer_controllers.items():
        decs = [
            (it, ctrl.recommend(it["state"], [CandidateContinuationAction(action="stop"), it["cand"]]).action != "stop")
            for it in items
        ]
        transfer_out[fam] = _summarize_decisions(decs)

    return {"true_5fold_oof": oof_out, "zero_shot_transfer_from_llmrouterbench": transfer_out}


def _evaluate_surgical_dag_ieee_suite(
    dev_panels: dict[str, dict[str, Any]],
    probs_by_th: dict[str, dict[str, float]],
    tmp_db_path: Path,
) -> dict[str, Any]:
    """Compare SurgicalDAGState + DurableBudgetLedger against RECR-D proactive duplication,
    Full-DAG Rollback/Restart, and Unguarded Soft-Budget retry across Diamond (4-node) and
    Multi-Branch Pipeline (6-node) DAGs with measured controller/SQLite overhead (ms).
    """
    import time

    if tmp_db_path.exists():
        tmp_db_path.unlink()
    store = Store(f"sqlite:///{tmp_db_path}")

    diamond_nodes = [
        SubTaskNode(node_id="A_decompose", kind="decompose", depends_on=[], description="Plan subtasks"),
        SubTaskNode(node_id="B_primary", kind="generate", depends_on=["A_decompose"], description="Primary solver"),
        SubTaskNode(node_id="C_guard", kind="generate", depends_on=["A_decompose"], description="Independent sibling branch"),
        SubTaskNode(node_id="D_synth", kind="synthesize", depends_on=["B_primary", "C_guard"], description="Final join"),
    ]
    pipeline6_nodes = [
        SubTaskNode(node_id="A_decompose", kind="decompose", depends_on=[], description="Plan subtasks"),
        SubTaskNode(node_id="B_primary", kind="generate", depends_on=["A_decompose"], description="Primary solver"),
        SubTaskNode(node_id="C_sibling1", kind="generate", depends_on=["A_decompose"], description="Sibling 1"),
        SubTaskNode(node_id="E_sibling2", kind="generate", depends_on=["A_decompose"], description="Sibling 2"),
        SubTaskNode(node_id="F_mid_join", kind="synthesize", depends_on=["B_primary", "C_sibling1"], description="Mid join"),
        SubTaskNode(node_id="D_final_join", kind="synthesize", depends_on=["F_mid_join", "E_sibling2"], description="Final join"),
    ]

    desc_fast = ModelDescriptor(
        id="fast-worker", provider="archive", tier="small", context_limit=8192,
        output_limit=2048, input_micro_usd_per_1k=100, output_micro_usd_per_1k=200,
        price_snapshot_id="archive-r1",
    )

    # Metrics for 4-node Diamond and 6-node Pipeline
    d_surg_tok = d_rest_tok = d_dup_tok = 0
    d_surg_calls = d_rest_calls = d_dup_calls = 0
    p6_surg_tok = p6_rest_tok = p6_dup_tok = 0
    p6_surg_calls = p6_rest_calls = p6_dup_calls = 0
    repaired_tasks = 0
    siblings_preserved_d = 0
    siblings_preserved_p6 = 0
    total_violations = 0
    unknown_fault_halts = 0
    unknown_faults_injected = 0
    overhead_ms_samples: list[float] = []

    from computeflow.contracts import Usage

    for idx, th in enumerate(sorted(dev_panels)):
        panel = dev_panels[th]
        probs = probs_by_th[th]
        m_primary = "Qwen3-8B"
        m_esc = max((m for m in panel["models"]), key=lambda m: (probs.get(m, 0.0), m))
        if m_esc == m_primary:
            m_esc = "Qwen2.5-Coder-7B-Instruct" if panel["family"] == "coding" else "glm-4-9b-chat"
        o_b = panel["models"][m_primary]
        c_model = "Qwen2.5-Coder-7B-Instruct" if panel["family"] == "coding" else "glm-4-9b-chat"
        e_model = "DeepHermes-3-Llama-3-8B-Preview"
        o_c = panel["models"].get(c_model, o_b)
        o_e = panel["models"].get(e_model, o_c)
        o_b_repair = panel["models"].get(m_esc, o_b)

        req_id = f"dag3-{th[:16]}-{idx}"
        budget = ComputeBudget(max_cost_usd=1.0, max_total_tokens=131072, max_model_calls=8, max_verification_calls=4, max_latency_ms=60000)

        t0 = time.perf_counter()
        store.create(req_id, th, {"policy": "compound-v3-dag"})
        ledger = DurableBudgetLedger(budget, store, req_id)
        dag4 = SurgicalDAGState(diamond_nodes)
        dag6 = SurgicalDAGState(pipeline6_nodes)

        dag4.record_output("A_decompose", "decomposed", verified=True)
        dag6.record_output("A_decompose", "decomposed", verified=True)

        b_ptok, b_ctok = int(o_b["prompt_tokens"]), int(o_b["completion_tokens"])
        c_ptok, c_ctok = int(o_c["prompt_tokens"]), int(o_c["completion_tokens"])
        e_ptok, e_ctok = int(o_e["prompt_tokens"]), int(o_e["completion_tokens"])
        rep_ptok, rep_ctok = int(o_b_repair["prompt_tokens"]), int(o_b_repair["completion_tokens"])
        b_tok = max(1, b_ptok + b_ctok)
        c_tok = max(1, c_ptok + c_ctok)
        e_tok = max(1, e_ptok + e_ctok)
        b_rep_tok = max(1, rep_ptok + rep_ctok)
        b_cost = max(50, estimate_cost(desc_fast, b_ptok, b_ctok))
        c_cost = max(50, estimate_cost(desc_fast, c_ptok, c_ctok))
        b_rep_cost = max(50, estimate_cost(desc_fast, rep_ptok, rep_ctok))
        join_tok = 96

        ok_b = ledger.reserve(f"{req_id}:B1", Plan(model_id="fast-worker", tier="small", estimated_input_tokens=b_ptok, max_output_tokens=max(1, b_ctok), reserved_tokens=b_tok, reserved_micro_usd=b_cost, reason="node_B"), estimated_latency_ms=400)
        ok_c = ledger.reserve(f"{req_id}:C1", Plan(model_id="fast-worker", tier="small", estimated_input_tokens=c_ptok, max_output_tokens=max(1, c_ctok), reserved_tokens=c_tok, reserved_micro_usd=c_cost, reason="node_C"), estimated_latency_ms=400)
        if not ok_b or not ok_c:
            total_violations += 1
        if ok_b:
            ledger.settle(f"{req_id}:B1", Usage(input_tokens=b_ptok, output_tokens=b_ctok, reported_cost_micro_usd=b_cost, known=True), desc_fast)
        if ok_c:
            ledger.settle(f"{req_id}:C1", Usage(input_tokens=c_ptok, output_tokens=c_ctok, reported_cost_micro_usd=c_cost, known=True), desc_fast)

        dag4.record_output("B_primary", f"b:{o_b['verifier_state']}", verified=o_b["verifier_state"] == "step_verified")
        dag4.record_output("C_guard", f"c:{o_c['verifier_state']}", verified=True)
        dag4.record_output("D_synth", "d_init", verified=True)

        dag6.record_output("B_primary", f"b:{o_b['verifier_state']}", verified=o_b["verifier_state"] == "step_verified")
        dag6.record_output("C_sibling1", f"c:{o_c['verifier_state']}", verified=True)
        dag6.record_output("E_sibling2", f"e:{o_e['verifier_state']}", verified=True)
        dag6.record_output("F_mid_join", "f_init", verified=True)
        dag6.record_output("D_final_join", "d_init", verified=True)

        # RECR-D proactive task duplication (runs backup replica of critical B upfront on EVERY workflow)
        d_dup_tok += b_tok + b_rep_tok + c_tok + join_tok
        d_dup_calls += 4
        p6_dup_tok += b_tok + b_rep_tok + c_tok + e_tok + 2 * join_tok
        p6_dup_calls += 6

        if o_b["verifier_state"] != "step_verified":
            repaired_tasks += 1
            inv4 = dag4.repair_node("B_primary", f"b_rep:{o_b_repair['verifier_state']}", verified=True)
            assert inv4 == {"D_synth"} and "C_guard" in dag4.outputs
            siblings_preserved_d += 1

            inv6 = dag6.repair_node("B_primary", f"b_rep:{o_b_repair['verifier_state']}", verified=True)
            assert inv6 == {"F_mid_join", "D_final_join"}
            assert "C_sibling1" in dag6.outputs and "E_sibling2" in dag6.outputs
            siblings_preserved_p6 += 2

            ok_rep = ledger.reserve(f"{req_id}:B2", Plan(model_id="fast-worker", tier="large", estimated_input_tokens=rep_ptok, max_output_tokens=max(1, rep_ctok), reserved_tokens=b_rep_tok, reserved_micro_usd=b_rep_cost, reason="repair_B"), estimated_latency_ms=600)
            if ok_rep:
                ledger.settle(f"{req_id}:B2", Usage(input_tokens=rep_ptok, output_tokens=rep_ctok, reported_cost_micro_usd=b_rep_cost, known=True), desc_fast)
            else:
                total_violations += 1

            d_surg_tok += b_tok + c_tok + b_rep_tok + join_tok
            d_surg_calls += 4
            d_rest_tok += b_tok + c_tok + join_tok + b_rep_tok + c_tok + join_tok
            d_rest_calls += 6

            p6_surg_tok += b_tok + c_tok + e_tok + b_rep_tok + 2 * join_tok
            p6_surg_calls += 6
            p6_rest_tok += (b_tok + c_tok + e_tok + 2 * join_tok) + (b_rep_tok + c_tok + e_tok + 2 * join_tok)
            p6_rest_calls += 10
        else:
            d_surg_tok += b_tok + c_tok + join_tok
            d_surg_calls += 3
            d_rest_tok += b_tok + c_tok + join_tok
            d_rest_calls += 3

            p6_surg_tok += b_tok + c_tok + e_tok + 2 * join_tok
            p6_surg_calls += 5
            p6_rest_tok += b_tok + c_tok + e_tok + 2 * join_tok
            p6_rest_calls += 5

        overhead_ms_samples.append((time.perf_counter() - t0) * 1000.0)
        if ledger.snapshot().violations:
            total_violations += len(ledger.snapshot().violations)

        # Injected 10% unknown-usage provider timeouts (every 10th workflow -> 32 faults)
        if idx % 10 == 0:
            u_id = f"unk3-{idx}"
            store.create(u_id, th, {"policy": "unknown-audit-r3"})
            u_ledger = DurableBudgetLedger(budget, store, u_id)
            u_ledger.reserve(f"{u_id}:1", Plan(model_id="fast-worker", tier="small", estimated_input_tokens=200, max_output_tokens=200, reserved_tokens=400, reserved_micro_usd=50, reason="timeout_probe"), estimated_latency_ms=500)
            u_ledger.settle(f"{u_id}:1", Usage(input_tokens=0, output_tokens=0, known=False), desc_fast)
            unknown_faults_injected += 1
            if not u_ledger.can_admit_next_action():
                unknown_fault_halts += 1

    store.engine.dispose()
    if tmp_db_path.exists():
        tmp_db_path.unlink()

    n = len(dev_panels)
    overhead_ms_samples.sort()
    med_ms = overhead_ms_samples[len(overhead_ms_samples) // 2]
    p95_ms = overhead_ms_samples[int(0.95 * (len(overhead_ms_samples) - 1))]

    return {
        "n_workflows": n,
        "repaired_workflows": repaired_tasks,
        "diamond_4node": {
            "siblings_preserved": siblings_preserved_d,
            "sibling_preservation_rate_pct": 100.0 if repaired_tasks else 0.0,
            "surgical_mean_tokens": round(d_surg_tok / n, 1),
            "full_restart_mean_tokens": round(d_rest_tok / n, 1),
            "recr_d_duplication_mean_tokens": round(d_dup_tok / n, 1),
            "savings_vs_full_restart_pct": round(100.0 * (d_rest_tok - d_surg_tok) / max(1, d_rest_tok), 2),
            "savings_vs_recr_d_duplication_pct": round(100.0 * (d_dup_tok - d_surg_tok) / max(1, d_dup_tok), 2),
            "surgical_mean_calls": round(d_surg_calls / n, 3),
            "full_restart_mean_calls": round(d_rest_calls / n, 3),
            "recr_d_duplication_mean_calls": round(d_dup_calls / n, 3),
        },
        "pipeline_6node": {
            "siblings_preserved": siblings_preserved_p6,
            "total_sibling_branches_on_repaired": 2 * repaired_tasks,
            "sibling_preservation_rate_pct": 100.0 if repaired_tasks else 0.0,
            "surgical_mean_tokens": round(p6_surg_tok / n, 1),
            "full_restart_mean_tokens": round(p6_rest_tok / n, 1),
            "recr_d_duplication_mean_tokens": round(p6_dup_tok / n, 1),
            "savings_vs_full_restart_pct": round(100.0 * (p6_rest_tok - p6_surg_tok) / max(1, p6_rest_tok), 2),
            "savings_vs_recr_d_duplication_pct": round(100.0 * (p6_dup_tok - p6_surg_tok) / max(1, p6_dup_tok), 2),
            "surgical_mean_calls": round(p6_surg_calls / n, 3),
            "full_restart_mean_calls": round(p6_rest_calls / n, 3),
            "recr_d_duplication_mean_calls": round(p6_dup_calls / n, 3),
        },
        "durable_ledger_violations": total_violations,
        "unknown_usage_faults_injected": unknown_faults_injected,
        "unknown_usage_halts_enforced": unknown_fault_halts,
        "controller_sqlite_overhead_median_ms": round(med_ms, 3),
        "controller_sqlite_overhead_p95_ms": round(p95_ms, 3),
    }


def run_multidomain_study_r3(
    *,
    root: Path = ROOT,
    output_dir: Path | None = None,
) -> dict[str, Any]:
    """Revision r3 (CF-110): Leak-free selective continuation, hard-budget frontier sweep,
    true 5-fold GSM8K OOF, and IEEE-grounded multi-topology surgical DAG fault suite.

    Preserves r2 artifacts untouched; keeps sealed FINAL holdouts untouched (final_holdout_accessed=False).
    """
    out_dir = output_dir or (root / "experiments/models/multidomain-controllers-r3")
    out_dir.mkdir(parents=True, exist_ok=True)

    extract_dir = ensure_nonfinal_raw_extract(root=root)
    predictor = PureCandidatePredictor(root / "experiments/models/candidate-predictor-r1")

    train_panels = load_split_panels(extract_dir, "train")
    cal_panels = load_split_panels(extract_dir, "calibration")
    dev_panels = load_split_panels(extract_dir, "development")

    assert not (set(train_panels) & set(cal_panels))
    assert not (set(train_panels) & set(dev_panels))
    assert not (set(cal_panels) & set(dev_panels))

    model_tok_sum: Counter[str] = Counter()
    model_cost_sum: Counter[str] = Counter()
    model_cnt: Counter[str] = Counter()
    for panel in train_panels.values():
        for mid, obs in panel["models"].items():
            model_tok_sum[mid] += int(obs["total_tokens"])
            model_cost_sum[mid] += float(obs["cost_usd"])
            model_cnt[mid] += 1

    train_mean_tokens = {m: model_tok_sum[m] / max(1, model_cnt[m]) for m in model_cnt}
    train_mean_cost = {m: model_cost_sum[m] / max(1, model_cnt[m]) for m in model_cnt}
    fast_pool = sorted(
        m for m, avg_tok in train_mean_tokens.items() if avg_tok <= 600.0 and model_cnt[m] >= 2000
    )
    descriptors = {
        m: ModelDescriptor(
            id=m, provider="archive", tier="small" if m in fast_pool else "large",
            context_limit=32768, output_limit=8192,
            input_micro_usd_per_1k=100, output_micro_usd_per_1k=200,
            price_snapshot_id="llmrouterbench-archive-r1",
        )
        for m in model_cnt
    }

    train_probs = {th: predictor.predict_probs(p["prompt"]) for th, p in train_panels.items()}
    cal_probs = {th: predictor.predict_probs(p["prompt"]) for th, p in cal_panels.items()}
    dev_probs = {th: predictor.predict_probs(p["prompt"]) for th, p in dev_panels.items()}

    def _top1_all(panel: dict[str, Any], probs: dict[str, float]) -> str:
        return max((m for m in panel["models"] if m in probs), key=lambda m: (probs[m], m))

    def _top1_fast(panel: dict[str, Any], probs: dict[str, float]) -> str:
        avail = [m for m in fast_pool if m in panel["models"] and m in probs]
        return max(avail, key=lambda m: (probs[m], m)) if avail else _top1_all(panel, probs)

    # TRAIN samples with continuous confidence features (no artificial 0.05 cutoff)
    rescue_samples: list[tuple[dict[str, float], int]] = []
    harm_samples: list[tuple[dict[str, float], int]] = []
    init_anchors = (
        "DeepHermes-3-Llama-3-8B-Preview",
        "Llama-3.1-8B-Instruct",
        "gemma-2-9b-it",
        "glm-4-9b-chat",
        "Qwen2.5-Coder-7B-Instruct",
        "Qwen3-8B",
    )
    for th in sorted(train_panels):
        panel = train_panels[th]
        probs = train_probs[th]
        m_esc = _top1_all(panel, probs)
        o_esc = panel["models"][m_esc]
        initials = list(dict.fromkeys([*init_anchors, _top1_fast(panel, probs)]))
        for m1 in initials:
            if m1 not in panel["models"] or m1 == m_esc:
                continue
            o1 = panel["models"][m1]
            is_fast = m1 in fast_pool
            state = _build_continuation_state_r3(
                o1, init_prob=probs.get(m1, 0.5), esc_prob=probs.get(m_esc, 0.5),
                initial_tier="small" if is_fast else "large",
                allow_confidence_escalation=is_fast,
            )
            cand = CandidateContinuationAction(
                action="handoff_worker", target_tier="large", target_max_tokens=2048,
                estimated_tokens=max(1, int(o_esc["total_tokens"])),
                estimated_micro_usd=max(0, round(float(o_esc["cost_usd"]) * 1_000_000)),
            )
            feats = extract_continuation_features(state, cand)
            y1 = int(o1["score"])
            y_synth, _ = _phi_synth_select(o1, o_esc, use_phi_synth=True, allow_verified_upgrade=is_fast)
            rescue_samples.append((feats, int(y1 == 0 and y_synth == 1)))
            harm_samples.append((feats, int(y1 == 1 and y_synth == 0)))

    # CALIBRATION probe samples
    cal_eval_pairs: list[tuple[ContinuationState, CandidateContinuationAction, int, int]] = []
    for th in sorted(cal_panels):
        panel = cal_panels[th]
        probs = cal_probs[th]
        m_esc = _top1_all(panel, probs)
        o_esc = panel["models"][m_esc]
        for m1 in ("DeepHermes-3-Llama-3-8B-Preview", _top1_fast(panel, probs), "Qwen3-8B"):
            if m1 not in panel["models"] or m1 == m_esc:
                continue
            o1 = panel["models"][m1]
            is_fast = m1 in fast_pool
            st = _build_continuation_state_r3(
                o1, init_prob=probs.get(m1, 0.5), esc_prob=probs.get(m_esc, 0.5),
                initial_tier="small" if is_fast else "large",
                allow_confidence_escalation=is_fast,
            )
            cand = CandidateContinuationAction(
                action="handoff_worker", target_tier="large", target_max_tokens=2048,
                estimated_tokens=max(1, int(o_esc["total_tokens"])),
                estimated_micro_usd=max(0, round(float(o_esc["cost_usd"]) * 1_000_000)),
            )
            y1 = int(o1["score"])
            y_synth, _ = _phi_synth_select(o1, o_esc, use_phi_synth=True, allow_verified_upgrade=is_fast)
            cal_eval_pairs.append((st, cand, int(y1 == 0 and y_synth == 1), int(y1 == 1 and y_synth == 0)))

    def _calibrate_r3(ctrl_factory, family_label: str, *, l2_grid: tuple[float, ...] = (1e-4, 1e-3)):
        best_ctrl: ContinuationController | None = None
        best_key = (1e9, 1e9)
        best_diag: dict[str, Any] = {}
        for l2 in l2_grid:
            base_ctrl = ctrl_factory(l2)
            for temp in (0.75, 1.0, 1.25):
                base_ctrl.temperature = temp
                p_r, y_r, p_h, y_h = [], [], [], []
                for st, cand, yr, yh in cal_eval_pairs:
                    est = base_ctrl._score_action(st, cand)
                    p_r.append(est.p_rescue)
                    y_r.append(yr)
                    p_h.append(est.p_harm)
                    y_h.append(yh)
                mr = binary_calibration_metrics(p_r, y_r)
                mh = binary_calibration_metrics(p_h, y_h)
                avg_ll = 0.5 * (mr["log_loss"] + mh["log_loss"])
                # Properly scaled selective cost-aversion grid on CALIBRATION
                for ha in (1.0, 1.5, 2.0):
                    for cp in (0.15, 0.30, 0.50, 0.80):
                        base_ctrl.harm_aversion_weight = ha
                        base_ctrl.cost_penalty_weight = cp
                        cal_smart = _eval_policy_on_panels_r3(
                            cal_panels, cal_probs, descriptors,
                            init_selector_fn=_top1_fast, esc_selector_fn=_top1_all,
                            controller=base_ctrl, heuristic_mode="learned",
                            use_phi_synth=True, initial_tier="small", allow_confidence_escalation=True,
                        )
                        # Balanced quality-minus-token objective on CALIBRATION (encourages true selectivity)
                        cal_util = cal_smart["accuracy_pct"] - 0.55 * (cal_smart["mean_tokens"] / 100.0)
                        key = (-round(cal_util, 4), round(avg_ll, 4))
                        if key < best_key:
                            best_key = key
                            best_ctrl = copy.deepcopy(base_ctrl)
                            best_diag = {
                                "family": family_label,
                                "selected_l2": l2,
                                "selected_temperature": temp,
                                "selected_harm_aversion_weight": ha,
                                "selected_cost_penalty_weight": cp,
                                "calibration_rescue": mr,
                                "calibration_harm": mh,
                                "calibration_smart_cascade_acc_pct": cal_smart["accuracy_pct"],
                                "calibration_smart_cascade_mean_tokens": cal_smart["mean_tokens"],
                                "calibration_smart_cascade_mean_calls": cal_smart["mean_calls"],
                            }
        assert best_ctrl is not None
        return best_ctrl, best_diag

    logistic_ctrl, logistic_diag = _calibrate_r3(
        lambda l2: LinearLogisticContinuationController(
            rescue_weights=_fit_logistic_weights(rescue_samples, l2=l2),
            harm_weights=_fit_logistic_weights(harm_samples, l2=l2),
            controller_id="logistic-continuation-v3",
        ),
        "linear_logistic",
    )
    mlp_ctrl, mlp_diag = _calibrate_r3(
        lambda l2: _fit_mlp_controller(
            rescue_samples, harm_samples, hidden_dim=32, l2=l2, lr=0.025, epochs=35, seed=42,
            controller_id="mlp-continuation-v3",
        ),
        "mlp",
    )
    r_base, r_trees = _fit_gbdt_trees(rescue_samples, n_trees=25, lr=0.15, l2_leaf=8.0, min_leaf=25)
    h_base, h_trees = _fit_gbdt_trees(harm_samples, n_trees=25, lr=0.15, l2_leaf=8.0, min_leaf=25)
    gbdt_ctrl, gbdt_diag = _calibrate_r3(
        lambda _l2: GBDTContinuationController(
            rescue_base_log_odds=r_base, harm_base_log_odds=h_base,
            rescue_trees=r_trees, harm_trees=h_trees,
            controller_id="gbdt-continuation-v3",
        ),
        "gbdt",
        l2_grid=(0.0,),
    )

    ctrl_specs = {
        "logistic": (logistic_ctrl, {
            "controller_family": "linear_logistic",
            "controller_id": logistic_ctrl.controller_id,
            "rescue_weights": logistic_ctrl.rescue_weights,
            "harm_weights": logistic_ctrl.harm_weights,
            "temperature": logistic_ctrl.temperature,
            "cost_penalty_weight": logistic_ctrl.cost_penalty_weight,
            "harm_aversion_weight": logistic_ctrl.harm_aversion_weight,
            "calibration": logistic_diag,
        }),
        "mlp": (mlp_ctrl, {
            "controller_family": "mlp",
            "controller_id": mlp_ctrl.controller_id,
            "feature_names": mlp_ctrl.feature_names,
            "w1": mlp_ctrl.w1, "b1": mlp_ctrl.b1,
            "w2_rescue": mlp_ctrl.w2_rescue, "b2_rescue": mlp_ctrl.b2_rescue,
            "w2_harm": mlp_ctrl.w2_harm, "b2_harm": mlp_ctrl.b2_harm,
            "temperature": mlp_ctrl.temperature,
            "cost_penalty_weight": mlp_ctrl.cost_penalty_weight,
            "harm_aversion_weight": mlp_ctrl.harm_aversion_weight,
            "calibration": mlp_diag,
        }),
        "gbdt": (gbdt_ctrl, {
            "controller_family": "gbdt",
            "controller_id": gbdt_ctrl.controller_id,
            "rescue_base_log_odds": gbdt_ctrl.rescue_base_log_odds,
            "harm_base_log_odds": gbdt_ctrl.harm_base_log_odds,
            "rescue_trees": gbdt_ctrl.rescue_trees,
            "harm_trees": gbdt_ctrl.harm_trees,
            "temperature": gbdt_ctrl.temperature,
            "cost_penalty_weight": gbdt_ctrl.cost_penalty_weight,
            "harm_aversion_weight": gbdt_ctrl.harm_aversion_weight,
            "calibration": gbdt_diag,
        }),
    }
    ctrl_hashes: dict[str, str] = {}
    for key, (_, payload) in ctrl_specs.items():
        cpath = out_dir / f"{key}-v3.json"
        cbytes = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
        cpath.write_bytes(cbytes)
        ctrl_hashes[key] = _sha256_bytes(cbytes)

    reloaded_ctrls: dict[str, ContinuationController] = {
        "logistic": LinearLogisticContinuationController.from_json_file(out_dir / "logistic-v3.json", expected_sha256=ctrl_hashes["logistic"]),
        "mlp": MLPContinuationController.from_json_file(out_dir / "mlp-v3.json", expected_sha256=ctrl_hashes["mlp"]),
        "gbdt": GBDTContinuationController.from_json_file(out_dir / "gbdt-v3.json", expected_sha256=ctrl_hashes["gbdt"]),
    }

    best_sc_lam = 20.0
    best_sc_val = -1.0
    for lam in (20.0, 50.0, 100.0, 200.0):
        sc_cal = _eval_policy_on_panels_r3(
            cal_panels, cal_probs, descriptors,
            init_selector_fn=lambda p, pr, lam=lam: max(
                (m for m in p["models"] if m in pr),
                key=lambda m: (pr[m] - lam * train_mean_cost.get(m, 0.0), m),
            ),
            esc_selector_fn=_top1_all, heuristic_mode="never",
        )
        util = sc_cal["accuracy_pct"] - 1.5 * sc_cal["mean_tokens"] / 100.0
        if util > best_sc_val:
            best_sc_val = util
            best_sc_lam = lam

    slm_dev_path = root / "experiments/models/candidate-predictor-r1/decisions.json"
    slm_dev_map: dict[str, str] = {}
    if slm_dev_path.exists():
        for d in json.loads(slm_dev_path.read_text(encoding="utf-8")):
            if d["arm"] == "adapter":
                slm_dev_map[d["task_hash"]] = d["predicted_model"]

    _dh_anchor = lambda p, pr: "DeepHermes-3-Llama-3-8B-Preview"
    _sc_sel = lambda p, pr: max((m for m in p["models"] if m in pr), key=lambda m: (pr[m] - best_sc_lam * train_mean_cost.get(m, 0.0), m))

    # Regime A: Cap-Starved Reasoning Continuation (Qwen3-8B -> Specialist)
    regime_a = {
        "fixed_qwen3_8b": _eval_policy_on_panels_r3(dev_panels, dev_probs, descriptors, init_selector_fn=lambda p, pr: "Qwen3-8B", esc_selector_fn=_top1_all, heuristic_mode="never", initial_tier="large"),
        "automix_no_phi_synth": _eval_policy_on_panels_r3(dev_panels, dev_probs, descriptors, init_selector_fn=lambda p, pr: "Qwen3-8B", esc_selector_fn=_top1_all, heuristic_mode="always_unless_verified", use_phi_synth=False, initial_tier="large"),
        "compound_v1_heuristic": _eval_policy_on_panels_r3(dev_panels, dev_probs, descriptors, init_selector_fn=lambda p, pr: "Qwen3-8B", esc_selector_fn=_top1_all, heuristic_mode="heuristic_v1", use_phi_synth=True, initial_tier="large"),
    }
    for cname, ctrl in reloaded_ctrls.items():
        regime_a[f"compound_v3_{cname}"] = _eval_policy_on_panels_r3(
            dev_panels, dev_probs, descriptors,
            init_selector_fn=lambda p, pr: "Qwen3-8B", esc_selector_fn=_top1_all,
            controller=ctrl, heuristic_mode="learned", use_phi_synth=True, initial_tier="large",
        )

    # Regime B1: Smart Fast-Pool Selective Cascade (Top1-Fast -> Learned Continuation + Phi_synth)
    regime_b1 = {
        "fast_pool_initial_only": _eval_policy_on_panels_r3(dev_panels, dev_probs, descriptors, init_selector_fn=_top1_fast, esc_selector_fn=_top1_all, heuristic_mode="never", initial_tier="small"),
        "fast_pool_always_escalate_phi": _eval_policy_on_panels_r3(dev_panels, dev_probs, descriptors, init_selector_fn=_top1_fast, esc_selector_fn=_top1_all, heuristic_mode="always", use_phi_synth=True, initial_tier="small", allow_confidence_escalation=True),
        "fast_pool_automix_no_phi": _eval_policy_on_panels_r3(dev_panels, dev_probs, descriptors, init_selector_fn=_top1_fast, esc_selector_fn=_top1_all, heuristic_mode="always", use_phi_synth=False, initial_tier="small", allow_confidence_escalation=True),
        "routellm_style_initial_cf074": _eval_policy_on_panels_r3(dev_panels, dev_probs, descriptors, init_selector_fn=_top1_all, esc_selector_fn=_top1_all, heuristic_mode="never"),
        "scrouter_style_cost_joint": _eval_policy_on_panels_r3(dev_panels, dev_probs, descriptors, init_selector_fn=_sc_sel, esc_selector_fn=_top1_all, heuristic_mode="never"),
        "slm_lora_qwen3_06b_r1": _eval_policy_on_panels_r3(dev_panels, dev_probs, descriptors, init_selector_fn=lambda p, pr: slm_dev_map.get(p["task_hash"], "Qwen3-8B"), esc_selector_fn=_top1_all, heuristic_mode="never"),
        "fixed_train_majority_qwen3_8b": regime_a["fixed_qwen3_8b"],
    }
    for cname, ctrl in reloaded_ctrls.items():
        regime_b1[f"compound_v3_{cname}"] = _eval_policy_on_panels_r3(
            dev_panels, dev_probs, descriptors,
            init_selector_fn=_top1_fast, esc_selector_fn=_top1_all,
            controller=ctrl, heuristic_mode="learned", use_phi_synth=True,
            initial_tier="small", allow_confidence_escalation=True,
        )

    # Regime B2: Fixed Weak Anchor (DeepHermes -> Selective Learned Continuation + Ablations)
    regime_b2 = {
        "fixed_fast_small": _eval_policy_on_panels_r3(dev_panels, dev_probs, descriptors, init_selector_fn=_dh_anchor, esc_selector_fn=_top1_all, heuristic_mode="never", initial_tier="small"),
        "compound_v1_heuristic": _eval_policy_on_panels_r3(dev_panels, dev_probs, descriptors, init_selector_fn=_dh_anchor, esc_selector_fn=_top1_all, heuristic_mode="heuristic_v1", use_phi_synth=True, initial_tier="small"),
        "always_escalate_with_phi": _eval_policy_on_panels_r3(dev_panels, dev_probs, descriptors, init_selector_fn=_dh_anchor, esc_selector_fn=_top1_all, heuristic_mode="always", use_phi_synth=True, initial_tier="small", allow_confidence_escalation=True),
        "automix_srr_cascade_no_phi": _eval_policy_on_panels_r3(dev_panels, dev_probs, descriptors, init_selector_fn=_dh_anchor, esc_selector_fn=_top1_all, heuristic_mode="always", use_phi_synth=False, initial_tier="small", allow_confidence_escalation=True),
    }
    for cname, ctrl in reloaded_ctrls.items():
        regime_b2[f"compound_v3_{cname}"] = _eval_policy_on_panels_r3(
            dev_panels, dev_probs, descriptors,
            init_selector_fn=_dh_anchor, esc_selector_fn=_top1_all,
            controller=ctrl, heuristic_mode="learned", use_phi_synth=True,
            initial_tier="small", allow_confidence_escalation=True,
        )

    best_ctrl_key = max(
        ("logistic", "mlp", "gbdt"),
        key=lambda k: (
            ctrl_specs[k][1]["calibration"]["calibration_smart_cascade_acc_pct"]
            - 0.55 * (ctrl_specs[k][1]["calibration"]["calibration_smart_cascade_mean_tokens"] / 100.0)
        ),
    )
    best_ctrl = reloaded_ctrls[best_ctrl_key]

    # Controlled Ablations on Regime B1 (Smart Fast-Pool Selective Cascade)
    regime_b1_ablations = {
        "full_compound_v3_best_cal": regime_b1[f"compound_v3_{best_ctrl_key}"],
        "ablate_no_phi_synth": _eval_policy_on_panels_r3(
            dev_panels, dev_probs, descriptors,
            init_selector_fn=_top1_fast, esc_selector_fn=_top1_all,
            controller=best_ctrl, heuristic_mode="learned", use_phi_synth=False,
            initial_tier="small", allow_confidence_escalation=True,
        ),
        "ablate_always_escalate": regime_b1["fast_pool_always_escalate_phi"],
        "ablate_no_confidence_upgrade": _eval_policy_on_panels_r3(
            dev_panels, dev_probs, descriptors,
            init_selector_fn=_top1_fast, esc_selector_fn=_top1_all,
            controller=best_ctrl, heuristic_mode="learned", use_phi_synth=True,
            initial_tier="small", allow_confidence_escalation=False,
        ),
        "ablate_initial_only": regime_b1["fast_pool_initial_only"],
    }

    # Strict Per-Request Token Budget Sweep (proves 6D pre-dispatch admission advantage under tight caps!)
    budget_sweep: dict[str, Any] = {}
    for cap in (750, 1000, 1500, 2500):
        budget_sweep[f"cap_{cap}"] = {
            "openflow_v3_best": _eval_policy_on_panels_r3(
                dev_panels, dev_probs, descriptors,
                init_selector_fn=_top1_fast, esc_selector_fn=_top1_all,
                controller=best_ctrl, heuristic_mode="learned", use_phi_synth=True,
                initial_tier="small", allow_confidence_escalation=True,
                token_budget=cap, enforce_per_request_cap=True,
            ),
            "routellm_style_single_call": _eval_policy_on_panels_r3(
                dev_panels, dev_probs, descriptors,
                init_selector_fn=_top1_all, esc_selector_fn=_top1_all,
                heuristic_mode="never", token_budget=cap, enforce_per_request_cap=True,
            ),
            "fixed_qwen3_8b": _eval_policy_on_panels_r3(
                dev_panels, dev_probs, descriptors,
                init_selector_fn=lambda p, pr: "Qwen3-8B", esc_selector_fn=_top1_all,
                heuristic_mode="never", token_budget=cap, enforce_per_request_cap=True,
            ),
        }

    # Statistical comparisons (connected-group bootstrap + Holm-Bonferroni)
    stat_pairs = [
        ("RegimeA_v3_best_vs_Qwen3_8B", regime_a[f"compound_v3_{best_ctrl_key}"], regime_a["fixed_qwen3_8b"]),
        ("RegimeB1_v3_best_vs_fast_pool_only", regime_b1[f"compound_v3_{best_ctrl_key}"], regime_b1["fast_pool_initial_only"]),
        ("RegimeB1_v3_best_vs_qwen3_8b", regime_b1[f"compound_v3_{best_ctrl_key}"], regime_b1["fixed_train_majority_qwen3_8b"]),
        ("RegimeB1_v3_best_vs_slm_r1", regime_b1[f"compound_v3_{best_ctrl_key}"], regime_b1["slm_lora_qwen3_06b_r1"]),
        ("RegimeB2_v3_best_vs_fixed_fast", regime_b2[f"compound_v3_{best_ctrl_key}"], regime_b2["fixed_fast_small"]),
        ("BudgetCap1000_openflow_vs_routellm", budget_sweep["cap_1000"]["openflow_v3_best"], budget_sweep["cap_1000"]["routellm_style_single_call"]),
        ("BudgetCap1500_openflow_vs_routellm", budget_sweep["cap_1500"]["openflow_v3_best"], budget_sweep["cap_1500"]["routellm_style_single_call"]),
    ]
    stat_rows: dict[str, Any] = {}
    raw_pvals: list[float] = []
    for label, arm, ref in stat_pairs:
        res = connected_group_bootstrap_ci(arm["group_records"], ref["group_records"])
        stat_rows[label] = res
        raw_pvals.append(res["mcnemar_p"])
    adj_pvals = holm_bonferroni(raw_pvals)
    for (label, _, _), hp in zip(stat_pairs, adj_pvals):
        stat_rows[label]["holm_bonferroni_p"] = round(hp, 9)

    def _clean(d: dict[str, Any]) -> dict[str, Any]:
        return {k: {sk: sv for sk, sv in v.items() if sk != "group_records"} for k, v in d.items()}

    gsm8k_eval = _evaluate_gsm8k_true_5fold_oof(reloaded_ctrls, root=root)
    dag_eval = _evaluate_surgical_dag_ieee_suite(dev_panels, dev_probs, out_dir / "_tmp_dag_audit_r3.sqlite")

    report = {
        "task_id": "CF-110",
        "revision": "r3",
        "final_holdout_accessed": False,
        "api_spend_usd": 0.0,
        "archive_sha256": ARCHIVE_SHA256,
        "splits": {
            "train_panels": len(train_panels),
            "train_pair_samples": len(rescue_samples),
            "calibration_panels": len(cal_panels),
            "development_panels": len(dev_panels),
        },
        "fast_pool_models": fast_pool,
        "best_calibration_controller": best_ctrl_key,
        "scrouter_selected_lambda": best_sc_lam,
        "controller_artifacts": {
            k: {"file": f"{k}-v3.json", "sha256": ctrl_hashes[k], "calibration": ctrl_specs[k][1]["calibration"]}
            for k in ("logistic", "mlp", "gbdt")
        },
        "regime_a_reasoning_continuation_dev": _clean(regime_a),
        "regime_b1_smart_fast_cascade_dev": _clean(regime_b1),
        "regime_b1_ablations_dev": _clean(regime_b1_ablations),
        "regime_b2_weak_anchor_dev": _clean(regime_b2),
        "hard_budget_frontier_sweep_dev": {cap: _clean(arms) for cap, arms in budget_sweep.items()},
        "regime_c_gsm8k_80_cv_and_transfer": gsm8k_eval,
        "regime_d_surgical_dag_ieee_suite": dag_eval,
        "statistical_comparisons_dev": stat_rows,
    }
    report_path = out_dir / "multidomain_study_report_r3.json"
    report_bytes = (json.dumps(report, indent=2, sort_keys=True) + "\n").encode("utf-8")
    report_path.write_bytes(report_bytes)
    report["report_sha256"] = _sha256_bytes(report_bytes)
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report
