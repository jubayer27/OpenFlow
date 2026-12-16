"""Human Evaluation & Usability Validation Toolkit for OpenFlow (CF-122).

Provides two publication-grade, strictly offline/zero-leakage human validation tracks:
1. Track 1 — Blinded Human A/B Quality & Efficiency Evaluation (`openflow-human-ab-v1`):
   - Generates randomized, blind per-rater CSV & standalone offline HTML grading forms
     while isolating the A/B key in a separate private JSON file.
   - Computes exact pairwise Cohen's kappa, multi-rater Fleiss' kappa, percent agreement,
     token/latency deltas, and feeds unblinded human judgments directly into
     `computeflow.research.general_chat_eval.evaluate_general_chat_panel`.
2. Track 2 — Counterbalanced Usability, Budget-Safety & SUS Study (`openflow-usability-study-v1`):
   - Generates counterbalanced task orders (Latin-square rotation) across participants.
   - Computes Brooke (1996) 10-item System Usability Scale (SUS, 0-100), per-task unaided
     completion rates with Wilson 95% CIs, median/IQR task times, and comprehension metrics.

This module never fabricates human observations or ratings; blank templates remain
explicitly marked unexecuted until real consented participants/raters complete them.
"""

from __future__ import annotations

import csv
import hashlib
import html
import json
import math
import random
import statistics
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from computeflow.research.general_chat_eval import (
    ChatEvalItem,
    _wilson_ci,
    evaluate_general_chat_panel,
)

# Standard Brooke (1996) 10-item System Usability Scale (SUS) statements (1=Strongly Disagree .. 5=Strongly Agree)
SUS_ITEMS: tuple[dict[str, Any], ...] = (
    {"id": "sus_q01", "polarity": "positive", "text": "I think that I would like to use this system frequently."},
    {"id": "sus_q02", "polarity": "negative", "text": "I found the system unnecessarily complex."},
    {"id": "sus_q03", "polarity": "positive", "text": "I thought the system was easy to use."},
    {
        "id": "sus_q04",
        "polarity": "negative",
        "text": "I think that I would need the support of a technical person to be able to use this system.",
    },
    {"id": "sus_q05", "polarity": "positive", "text": "I found the various functions in this system were well integrated."},
    {"id": "sus_q06", "polarity": "negative", "text": "I thought there was too much inconsistency in this system."},
    {
        "id": "sus_q07",
        "polarity": "positive",
        "text": "I would imagine that most people would learn to use this system very quickly.",
    },
    {"id": "sus_q08", "polarity": "negative", "text": "I found the system very cumbersome to use."},
    {"id": "sus_q09", "polarity": "positive", "text": "I felt very confident using the system."},
    {
        "id": "sus_q10",
        "polarity": "negative",
        "text": "I needed to learn a lot of things before I could get going with this system.",
    },
)

USABILITY_TASK_IDS: tuple[str, ...] = (
    "configure",
    "chat_context",
    "tight_budget_stop",
    "budget_receipt",
    "format_vs_correctness",
    "compound_dag_repair",
    "failure_cancel_unknown_usage",
    "history_privacy",
)


class HumanPromptSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prompt_id: str = Field(min_length=1, max_length=128)
    group_id: str = Field(min_length=1, max_length=128)
    category: Literal["explanation", "summarization", "writing", "brainstorming", "instruction", "other"]
    prompt: str = Field(min_length=1)
    rubric_criteria: str = Field(min_length=1)


class PairedRunRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prompt_id: str = Field(min_length=1, max_length=128)
    group_id: str = Field(min_length=1, max_length=128)
    category: Literal["explanation", "summarization", "writing", "brainstorming", "instruction", "other"]
    prompt: str = Field(min_length=1)
    rubric_criteria: str = Field(min_length=1)
    baseline_response: str
    candidate_response: str
    baseline_tokens: int = Field(ge=0)
    candidate_tokens: int = Field(ge=0)
    baseline_latency_ms: float = Field(ge=0.0)
    candidate_latency_ms: float = Field(ge=0.0)
    baseline_micro_usd: int = Field(ge=0, default=0)
    candidate_micro_usd: int = Field(ge=0, default=0)
    baseline_usage_known: bool = True
    candidate_usage_known: bool = True
    baseline_admission_violations: int = Field(ge=0, default=0)
    candidate_admission_violations: int = Field(ge=0, default=0)
    baseline_model_used: str = ""
    candidate_model_used: str = ""


class BlindedItemRating(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prompt_id: str = Field(min_length=1, max_length=128)
    a_passed: bool
    b_passed: bool
    a_score_1_to_5: int = Field(ge=1, le=5)
    b_score_1_to_5: int = Field(ge=1, le=5)
    preferred: Literal["A", "B", "tie"]
    notes: str = ""


class BlindedRaterSubmission(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["blinded-ab-rating-v1", "openflow-human-ab-rating-v1"] = "blinded-ab-rating-v1"
    rater_id: str = Field(min_length=1, max_length=64)
    packet_sha256: str = Field(min_length=16, max_length=64)
    ratings: list[BlindedItemRating] = Field(min_length=1)


def _sha256_canonical(payload: Any) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def default_general_chat_prompts() -> list[HumanPromptSpec]:
    """Return 30 independent general-chat prompts (6 per category, 30 distinct group_ids)."""
    raw_specs: list[tuple[str, str, str]] = [
        # Explanation (6)
        (
            "explanation",
            "Explain the difference between TCP and UDP to a first-year computer science student using one concrete real-world example for each, in under 150 words.",
            "Accurate distinction (reliability/ordering vs low-overhead datagrams), one concrete example each, <=150 words.",
        ),
        (
            "explanation",
            "Explain why floating-point addition in Python gives 0.1 + 0.2 == 0.30000000000000004 and show one safe way to handle currency amounts.",
            "Mentions binary IEEE-754 representation approximation and recommends Decimal or integer cents.",
        ),
        (
            "explanation",
            "What is a database transaction deadlock, how does it happen with two transactions, and name two standard prevention or recovery strategies?",
            "Clear two-transaction circular wait explanation plus two valid strategies (lock ordering, timeout, deadlock detection/rollback).",
        ),
        (
            "explanation",
            "Explain precision vs. recall in binary classification using a medical screening test example, and state which error is more dangerous there.",
            "Correct definitions of precision and recall, accurate medical screening mapping, identifies false negatives as critical.",
        ),
        (
            "explanation",
            "Explain what an HTTP 429 status code means and describe exponential backoff with jitter in three concise bullet points.",
            "Identifies rate limiting (Too Many Requests) and clearly defines backoff + randomized jitter in 3 bullets.",
        ),
        (
            "explanation",
            "Why do neural networks need non-linear activation functions between linear layers? Give an intuitive explanation without heavy proofs.",
            "Explains that composing linear maps stays linear, so non-linearity enables learning complex/non-linear decision boundaries.",
        ),
        # Summarization (6)
        (
            "summarization",
            "Summarize this incident note into 3 bullet points (Root Cause, Customer Impact, Next Action): 'At 14:10 UTC, a misconfigured TLS certificate rotation broke webhook delivery for 18% of EU merchants for 27 minutes. Checkout API stayed healthy. Ops rolled back the cert bundle at 14:37 UTC and will add canary staging checks before Friday.'",
            "Captures all 3 facts accurately (TLS cert misconfig, 18% EU webhooks for 27 min / checkout unaffected, canary checks before Friday) without hallucination.",
        ),
        (
            "summarization",
            "Condense the following policy excerpt into one plain-English sentence of at most 25 words: 'Subscribers may cancel their monthly software license at any point prior to the renewal timestamp; access remains active until the end of the already-paid billing cycle, and partial-month refunds are not issued.'",
            "Accurate meaning (cancel anytime, keep access through billing period, no partial refunds), single sentence, <=25 words.",
        ),
        (
            "summarization",
            "Extract the key decision, owner, and deadline from this meeting note in a 2-column Markdown table: 'Maya confirmed we will migrate the analytics warehouse from Redshift to ClickHouse after Q2 freeze. David will deliver the cost benchmark by June 15, and Priya will review schema compatibility by June 22.'",
            "Valid 2-column Markdown table with accurate decision (Redshift->ClickHouse), Maya/David/Priya roles, and June 15 / June 22 dates.",
        ),
        (
            "summarization",
            "Write a 2-sentence executive summary of these experiment results: 'Baseline v1 reached 78.4% accuracy at 1,420 tokens and 4.8s mean latency. Candidate v2 reached 84.1% accuracy at 980 tokens and 3.1s mean latency, with zero budget violations across 200 test items.'",
            "Exactly 2 sentences accurately reporting accuracy gain (+5.7 pp), lower tokens/latency, and zero violations.",
        ),
        (
            "summarization",
            "Summarize the trade-offs in this paragraph into Pros and Cons lists: 'Running a small 4B model locally eliminates per-token cloud fees and keeps private files on-device, but consumes 4 GB of RAM, drains laptop battery faster, and lags behind frontier models on obscure historical trivia.'",
            "Clean Pros (free/no fees, on-device privacy) and Cons (4 GB RAM, battery drain, weaker obscure trivia) matching source.",
        ),
        (
            "summarization",
            "Give a one-paragraph neutral abstract (<=60 words) for these notes: 'We surveyed 42 undergraduate engineering students on code-review tools. 31 preferred inline IDE comments over web portals, citing fewer context switches, while 11 preferred web portals for viewing large multi-file diffs.'",
            "Neutral tone, accurate counts (42 total, 31 IDE, 11 web) and reasons, <=60 words.",
        ),
        # Writing (6)
        (
            "writing",
            "Write a polite, concise email (<=100 words) to a professor asking for a 48-hour extension on a lab report due to a documented clinic visit, proposing a clear new submission time.",
            "Polite academic tone, mentions clinic visit, proposes exact 48h submission window, <=100 words.",
        ),
        (
            "writing",
            "Rewrite this harsh code-review comment so it is constructive and actionable while keeping the technical point: 'This function is unreadable garbage and you forgot to check for empty lists so it crashes.'",
            "Respectful, constructive phrasing that explicitly keeps both technical points (readability/refactoring and empty-list guard).",
        ),
        (
            "writing",
            "Draft a crisp GitHub release note (Added, Fixed, Known Limitation sections) for v1.2 of a CLI tool that added CSV export, fixed a UTF-8 crash on Windows, and does not yet support files over 2 GB.",
            "Contains all 3 required sections and all 3 exact facts clearly formatted.",
        ),
        (
            "writing",
            "Write a 3-sentence onboarding welcome message for a new open-source contributor explaining where to find beginner issues and how to run tests before opening a pull request.",
            "Welcoming tone, exactly 3 sentences, covers beginner issues and running tests pre-PR.",
        ),
        (
            "writing",
            "Draft a calm status-page update acknowledging elevated API latency right now, confirming engineers are investigating, and promising the next update in 30 minutes (do not invent a root cause).",
            "Calm, transparent, promises 30-min update, does NOT fabricate a root cause.",
        ),
        (
            "writing",
            "Write a short product comparison paragraph (<=90 words) helping a solo developer choose between SQLite and PostgreSQL for a local desktop tool vs. a multi-user web app.",
            "Accurate practical recommendation (SQLite for single-user local, PostgreSQL for concurrent multi-user web), <=90 words.",
        ),
        # Brainstorming (6)
        (
            "brainstorming",
            "Propose 4 practical ways a university research lab can cut LLM API costs by 40% without lowering answer quality on grading scripts. Include one potential pitfall for each.",
            "4 distinct practical ideas (e.g., caching, small-model routing, shorter prompts, local open models), each with a concrete pitfall.",
        ),
        (
            "brainstorming",
            "Brainstorm 5 edge-case test scenarios for a flight-booking REST API that handles seat reservations under high concurrency.",
            "5 distinct, concrete concurrency/edge cases (double booking, timeout/unknown state, partial payment failure, timezone/DST, idempotency retry).",
        ),
        (
            "brainstorming",
            "Suggest 3 low-budget evaluation ideas to verify whether an AI study assistant actually helps students learn rather than just giving away answers.",
            "3 concrete, feasible educational evaluation ideas measuring learning retention vs answer copying.",
        ),
        (
            "brainstorming",
            "List 4 realistic failure modes when deploying an autonomous coding agent inside a developer's laptop, ranked from highest to lowest risk, with one mitigation each.",
            "4 realistic security/reliability failure modes, explicitly ranked, each paired with a concrete mitigation.",
        ),
        (
            "brainstorming",
            "Brainstorm 3 distinct visualizations (chart type + axes) to show the trade-off between accuracy, cost, and latency for multi-model LLM routers.",
            "3 distinct chart designs with explicit axes/encodings suitable for 3-way accuracy/cost/latency trade-offs.",
        ),
        (
            "brainstorming",
            "Give 4 concrete ideas for making a local developer CLI tool feel faster to users even when a backend model call takes 3 seconds.",
            "4 actionable UX/engineering latency perceptions (streaming tokens, immediate status/progress, caching, optimistic local validation).",
        ),
        # Instruction / Structured & Reasoning (6)
        (
            "instruction",
            "Return ONLY a valid JSON object (no markdown fences, no commentary) with keys 'language', 'time_complexity', and 'is_stable' describing Python's built-in Timsort algorithm.",
            "Strict raw JSON only, exact 3 keys, correct values (Python, O(n log n), true).",
        ),
        (
            "instruction",
            "Write a Python function `def dedupe_preserve_order(items: list[int]) -> list[int]:` that removes duplicates while preserving first-seen order. Include a docstring with 2 `>>>` doctest examples.",
            "Correct O(n) Python implementation preserving order plus 2 valid `>>>` doctests.",
        ),
        (
            "instruction",
            "A team has a $120 budget for cloud GPUs. Instance A costs $1.50/hour and runs for 40 hours; Instance B costs $2.40/hour. What is the maximum whole number of hours Instance B can run without exceeding the budget? Show the steps clearly.",
            "Correct arithmetic: $1.50*40=$60 remaining=$60, 60/2.40=25 hours exact.",
        ),
        (
            "instruction",
            "Convert this cron expression `15 2 * * 1-5` into plain English and list the next two days it would run if today is Friday 09:00.",
            "Correctly reads 02:15 Monday-Friday; next two runs are Monday and Tuesday at 02:15.",
        ),
        (
            "instruction",
            "Write a SQL query (standard PostgreSQL) to find the top 3 customers by total completed order amount in 2026 from a table `orders(order_id, customer_id, status, amount_cents, created_at)`.",
            "Valid PostgreSQL filtering status='completed' and 2026 date range, GROUP BY customer_id, SUM(amount_cents), ORDER BY DESC LIMIT 3.",
        ),
        (
            "instruction",
            "Follow all 3 constraints strictly: (1) Write exactly 4 numbered lines, (2) Every line must start with a verb, (3) Mention 'budget', 'verification', and 'latency' at least once across the 4 lines.",
            "Strictly satisfies all 3 formatting/content constraints simultaneously.",
        ),
    ]

    return [
        HumanPromptSpec(
            prompt_id=f"hgc-{idx + 1:03d}",
            group_id=f"grp-hgc-{idx + 1:03d}",
            category=cat,  # type: ignore[arg-type]
            prompt=prompt,
            rubric_criteria=rubric,
        )
        for idx, (cat, prompt, rubric) in enumerate(raw_specs)
    ]


def _render_blinded_html(
    *,
    rater_id: str,
    packet_sha256: str,
    blinded_items: list[dict[str, Any]],
) -> str:
    """Render a zero-dependency standalone offline HTML grading form for a single human rater.

    Contains ZERO model names, token counts, latencies, or system labels (A/B only).
    """
    payload_json = json.dumps(
        {
            "schema_version": "blinded-ab-rating-v1",
            "rater_id": rater_id,
            "packet_sha256": packet_sha256,
            "items": blinded_items,
        },
        ensure_ascii=False,
    ).replace("</", "<\\/")

    safe_rater = html.escape(rater_id)
    safe_hash = html.escape(packet_sha256[:12])
    n_items = len(blinded_items)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>Blinded Evaluation Form — Rater {safe_rater}</title>
<style>
  :root {{ --bg:#f8fafc; --card:#ffffff; --ink:#0f172a; --muted:#475569; --border:#cbd5e1; --accent:#2563eb; }}
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: var(--bg); color: var(--ink); margin: 0; padding: 24px; line-height: 1.5; }}
  .wrap {{ max-width: 1080px; margin: 0 auto; }}
  .banner {{ background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 18px 22px; margin-bottom: 20px; }}
  .banner h1 {{ margin: 0 0 6px; font-size: 20px; }}
  .meta {{ color: var(--muted); font-size: 13px; }}
  .card {{ background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 18px 22px; margin-bottom: 18px; }}
  .hdr {{ display: flex; justify-content: space-between; align-items: center; gap: 12px; margin-bottom: 10px; }}
  .pill {{ background: #e2e8f0; color: #334155; font-size: 12px; padding: 2px 10px; border-radius: 999px; font-weight: 600; }}
  .prompt {{ background: #f1f5f9; border-left: 4px solid var(--accent); padding: 12px 14px; border-radius: 6px; white-space: pre-wrap; margin: 10px 0; }}
  .rubric {{ font-size: 13px; color: var(--muted); margin-bottom: 14px; }}
  .cols {{ display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }}
  @media (max-width: 780px) {{ .cols {{ grid-template-columns: 1fr; }} }}
  .resp {{ border: 1px solid var(--border); border-radius: 8px; padding: 12px; background: #fcfcfd; }}
  .resp h3 {{ margin: 0 0 8px; font-size: 14px; color: #1e293b; }}
  .resp pre {{ white-space: pre-wrap; word-break: break-word; font-family: inherit; font-size: 13.5px; margin: 0; max-height: 360px; overflow-y: auto; }}
  .controls {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 12px; margin-top: 14px; padding-top: 12px; border-top: 1px solid #e2e8f0; }}
  label {{ display: flex; flex-direction: column; gap: 4px; font-size: 12.5px; font-weight: 600; color: #334155; }}
  select, input[type="text"] {{ padding: 6px 8px; border: 1px solid var(--border); border-radius: 6px; font-size: 13px; background: #fff; }}
  .footer {{ position: sticky; bottom: 0; background: #0f172a; color: #fff; padding: 14px 20px; border-radius: 10px; display: flex; justify-content: space-between; align-items: center; gap: 12px; box-shadow: 0 6px 20px rgba(0,0,0,0.2); }}
  button {{ background: #22c55e; color: #052e16; border: none; border-radius: 8px; padding: 10px 18px; font-weight: 700; cursor: pointer; font-size: 14px; }}
  button:disabled {{ background: #64748b; color: #e2e8f0; cursor: not-allowed; }}
</style>
</head>
<body>
<div class="wrap">
  <div class="banner">
    <h1>Blinded Side-by-Side Response Evaluation (Rater: {safe_rater})</h1>
    <div class="meta">
      Items: {n_items} &middot; Packet hash: <code>{safe_hash}</code> &middot; Blinded A/B order randomized per prompt.
      Evaluate each response strictly against the prompt and rubric criteria. Progress auto-saves in your browser.
    </div>
  </div>
  <div id="items"></div>
  <div class="footer">
    <div id="status">Completed: 0 / {n_items}</div>
    <button id="exportBtn" disabled>Export Completed Ratings JSON</button>
  </div>
</div>
<script>
const PACKET = {payload_json};
const STORAGE_KEY = "blinded_eval_" + PACKET.rater_id + "_" + PACKET.packet_sha256.slice(0, 12);
let saved = {{}};
try {{ saved = JSON.parse(localStorage.getItem(STORAGE_KEY) || "{{}}"); }} catch (e) {{ saved = {{}}; }}

const container = document.getElementById("items");
const statusEl = document.getElementById("status");
const exportBtn = document.getElementById("exportBtn");

function esc(s) {{
  return String(s).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;");
}}

function isComplete(r) {{
  return r && (r.a_passed === true || r.a_passed === false)
    && (r.b_passed === true || r.b_passed === false)
    && Number.isInteger(r.a_score_1_to_5) && r.a_score_1_to_5 >= 1 && r.a_score_1_to_5 <= 5
    && Number.isInteger(r.b_score_1_to_5) && r.b_score_1_to_5 >= 1 && r.b_score_1_to_5 <= 5
    && ["A", "B", "tie"].includes(r.preferred);
}}

function updateStatus() {{
  let done = 0;
  for (const it of PACKET.items) {{
    if (isComplete(saved[it.prompt_id])) done++;
  }}
  statusEl.textContent = `Completed: ${{done}} / ${{PACKET.items.length}}`;
  exportBtn.disabled = done !== PACKET.items.length;
  try {{ localStorage.setItem(STORAGE_KEY, JSON.stringify(saved)); }} catch (e) {{}}
}}

function makeSelect(options, value, onChange) {{
  const sel = document.createElement("select");
  for (const [val, label] of options) {{
    const opt = document.createElement("option");
    opt.value = val;
    opt.textContent = label;
    if (String(value) === val) opt.selected = true;
    sel.appendChild(opt);
  }}
  sel.addEventListener("change", () => onChange(sel.value));
  return sel;
}}

PACKET.items.forEach((it, idx) => {{
  if (!saved[it.prompt_id]) saved[it.prompt_id] = {{ prompt_id: it.prompt_id, notes: "" }};
  const rec = saved[it.prompt_id];
  const card = document.createElement("div");
  card.className = "card";
  card.innerHTML = `
    <div class="hdr">
      <strong>#${{idx + 1}} &mdash; ${{esc(it.prompt_id)}}</strong>
      <span class="pill">${{esc(it.category)}}</span>
    </div>
    <div class="prompt">${{esc(it.prompt)}}</div>
    <div class="rubric"><strong>Rubric:</strong> ${{esc(it.rubric_criteria)}}</div>
    <div class="cols">
      <div class="resp"><h3>Response A</h3><pre>${{esc(it.response_a)}}</pre></div>
      <div class="resp"><h3>Response B</h3><pre>${{esc(it.response_b)}}</pre></div>
    </div>
  `;
  const ctrls = document.createElement("div");
  ctrls.className = "controls";

  const addField = (labelText, el) => {{
    const lbl = document.createElement("label");
    lbl.textContent = labelText;
    lbl.appendChild(el);
    ctrls.appendChild(lbl);
  }};

  addField("Response A Pass/Fail", makeSelect(
    [["", "-- choose --"], ["true", "Pass"], ["false", "Fail"]],
    rec.a_passed === undefined ? "" : String(rec.a_passed),
    (v) => {{ rec.a_passed = v === "" ? undefined : v === "true"; updateStatus(); }}
  ));
  addField("Response A Quality (1-5)", makeSelect(
    [["", "-- choose --"], ["1","1 - Poor"],["2","2 - Weak"],["3","3 - Acceptable"],["4","4 - Good"],["5","5 - Excellent"]],
    rec.a_score_1_to_5 || "",
    (v) => {{ rec.a_score_1_to_5 = v ? parseInt(v, 10) : undefined; updateStatus(); }}
  ));
  addField("Response B Pass/Fail", makeSelect(
    [["", "-- choose --"], ["true", "Pass"], ["false", "Fail"]],
    rec.b_passed === undefined ? "" : String(rec.b_passed),
    (v) => {{ rec.b_passed = v === "" ? undefined : v === "true"; updateStatus(); }}
  ));
  addField("Response B Quality (1-5)", makeSelect(
    [["", "-- choose --"], ["1","1 - Poor"],["2","2 - Weak"],["3","3 - Acceptable"],["4","4 - Good"],["5","5 - Excellent"]],
    rec.b_score_1_to_5 || "",
    (v) => {{ rec.b_score_1_to_5 = v ? parseInt(v, 10) : undefined; updateStatus(); }}
  ));
  addField("Overall Preference", makeSelect(
    [["", "-- choose --"], ["A", "Prefer A"], ["B", "Prefer B"], ["tie", "Tie"]],
    rec.preferred || "",
    (v) => {{ rec.preferred = v || undefined; updateStatus(); }}
  ));
  const noteInput = document.createElement("input");
  noteInput.type = "text";
  noteInput.placeholder = "Optional brief note";
  noteInput.value = rec.notes || "";
  noteInput.addEventListener("input", () => {{ rec.notes = noteInput.value; updateStatus(); }});
  addField("Optional Note", noteInput);

  card.appendChild(ctrls);
  container.appendChild(card);
}});

exportBtn.addEventListener("click", () => {{
  const out = {{
    schema_version: PACKET.schema_version,
    rater_id: PACKET.rater_id,
    packet_sha256: PACKET.packet_sha256,
    ratings: PACKET.items.map((it) => saved[it.prompt_id]),
  }};
  const blob = new Blob([JSON.stringify(out, null, 2)], {{ type: "application/json" }});
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = `rater_${{PACKET.rater_id}}_ratings.json`;
  a.click();
}});

updateStatus();
</script>
</body>
</html>
"""


def build_blinded_packet(
    runs: list[PairedRunRecord],
    *,
    baseline_name: str,
    candidate_name: str,
    rater_ids: list[str],
    out_dir: Path,
    seed: int = 122,
) -> dict[str, Any]:
    """Randomize A/B presentation per prompt and write isolated key + blind rater packets."""
    if not runs:
        raise ValueError("At least one PairedRunRecord is required")
    if len({r.prompt_id for r in runs}) != len(runs):
        raise ValueError("Duplicate prompt_id values found in runs")
    if not rater_ids:
        raise ValueError("At least one rater_id is required")

    out_dir.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)

    blinded_items: list[dict[str, Any]] = []
    key_entries: dict[str, dict[str, Any]] = {}

    for rec in runs:
        candidate_is_a = rng.random() < 0.5
        if candidate_is_a:
            resp_a, resp_b = rec.candidate_response, rec.baseline_response
            slot_a, slot_b = "candidate", "baseline"
        else:
            resp_a, resp_b = rec.baseline_response, rec.candidate_response
            slot_a, slot_b = "baseline", "candidate"

        blinded_items.append(
            {
                "prompt_id": rec.prompt_id,
                "category": rec.category,
                "prompt": rec.prompt,
                "rubric_criteria": rec.rubric_criteria,
                "response_a": resp_a,
                "response_b": resp_b,
            }
        )
        key_entries[rec.prompt_id] = {
            "group_id": rec.group_id,
            "category": rec.category,
            "A": slot_a,
            "B": slot_b,
            "baseline_tokens": rec.baseline_tokens,
            "candidate_tokens": rec.candidate_tokens,
            "baseline_latency_ms": rec.baseline_latency_ms,
            "candidate_latency_ms": rec.candidate_latency_ms,
            "baseline_micro_usd": rec.baseline_micro_usd,
            "candidate_micro_usd": rec.candidate_micro_usd,
            "baseline_usage_known": rec.baseline_usage_known,
            "candidate_usage_known": rec.candidate_usage_known,
            "baseline_admission_violations": rec.baseline_admission_violations,
            "candidate_admission_violations": rec.candidate_admission_violations,
            "baseline_model_used": rec.baseline_model_used,
            "candidate_model_used": rec.candidate_model_used,
        }

    packet_sha256 = _sha256_canonical(blinded_items)
    key_payload: dict[str, Any] = {
        "schema_version": "openflow-human-ab-key-v1",
        "baseline_name": baseline_name,
        "candidate_name": candidate_name,
        "seed": seed,
        "n_items": len(runs),
        "packet_sha256": packet_sha256,
        "notice": "PRIVATE ANSWER KEY — DO NOT SHARE WITH HUMAN RATERS BEFORE GRADING IS SEALED.",
        "entries": key_entries,
    }
    key_payload["key_sha256"] = _sha256_canonical(key_payload)

    key_path = out_dir / "private_answer_key.json"
    key_path.write_text(json.dumps(key_payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    created_packets: dict[str, dict[str, str]] = {}
    for rater in rater_ids:
        csv_path = out_dir / f"rater_{rater}_packet.csv"
        with csv_path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow(
                [
                    "prompt_id",
                    "category",
                    "prompt",
                    "rubric_criteria",
                    "response_a",
                    "response_b",
                    "a_passed_true_false",
                    "b_passed_true_false",
                    "a_score_1_to_5",
                    "b_score_1_to_5",
                    "preferred_A_B_tie",
                    "notes",
                ]
            )
            for item in blinded_items:
                writer.writerow(
                    [
                        item["prompt_id"],
                        item["category"],
                        item["prompt"],
                        item["rubric_criteria"],
                        item["response_a"],
                        item["response_b"],
                        "",
                        "",
                        "",
                        "",
                        "",
                        "",
                    ]
                )

        html_path = out_dir / f"rater_{rater}_grading_form.html"
        html_path.write_text(
            _render_blinded_html(rater_id=rater, packet_sha256=packet_sha256, blinded_items=blinded_items),
            encoding="utf-8",
        )
        created_packets[rater] = {"csv": str(csv_path), "html": str(html_path)}

    return {
        "answer_key_path": str(key_path),
        "packet_sha256": packet_sha256,
        "n_items": len(runs),
        "raters": created_packets,
    }


def cohen_kappa(labels_1: list[Any], labels_2: list[Any]) -> float | None:
    """Exact unweighted Cohen's kappa for two raters over identical item lists."""
    if len(labels_1) != len(labels_2) or not labels_1:
        raise ValueError("Label lists must be non-empty and equal length")
    n = len(labels_1)
    categories = sorted(set(labels_1) | set(labels_2), key=str)
    po = sum(1 for a, b in zip(labels_1, labels_2, strict=True) if a == b) / n
    pe = sum(
        (sum(1 for a in labels_1 if a == c) / n) * (sum(1 for b in labels_2 if b == c) / n)
        for c in categories
    )
    if math.isclose(1.0 - pe, 0.0, abs_tol=1e-12):
        return 1.0 if math.isclose(po, 1.0, abs_tol=1e-12) else None
    return round((po - pe) / (1.0 - pe), 6)


def fleiss_kappa(ratings_by_item: list[list[Any]]) -> float | None:
    """Exact Fleiss' kappa for N items rated by k >= 2 raters."""
    if not ratings_by_item:
        raise ValueError("ratings_by_item must be non-empty")
    k = len(ratings_by_item[0])
    if k < 2:
        return None
    if any(len(row) != k for row in ratings_by_item):
        raise ValueError("All items must have the same number of raters")

    n = len(ratings_by_item)
    categories = sorted({val for row in ratings_by_item for val in row}, key=str)
    cat_totals = {c: 0 for c in categories}
    p_items: list[float] = []
    for row in ratings_by_item:
        counts = {c: sum(1 for v in row if v == c) for c in categories}
        for c, cnt in counts.items():
            cat_totals[c] += cnt
        p_i = (sum(cnt * cnt for cnt in counts.values()) - k) / (k * (k - 1))
        p_items.append(p_i)

    p_bar = sum(p_items) / n
    p_e = sum((cnt / (n * k)) ** 2 for cnt in cat_totals.values())
    if math.isclose(1.0 - p_e, 0.0, abs_tol=1e-12):
        return 1.0 if math.isclose(p_bar, 1.0, abs_tol=1e-12) else None
    return round((p_bar - p_e) / (1.0 - p_e), 6)


def score_blinded_human_ratings(
    *,
    answer_key: dict[str, Any],
    submissions: list[BlindedRaterSubmission],
    min_independent_groups: int = 30,
) -> dict[str, Any]:
    """Unblind human rater submissions, compute inter-rater reliability, and run paired stats."""
    if not submissions:
        raise ValueError("At least one BlindedRaterSubmission is required")
    rater_ids = [s.rater_id for s in submissions]
    if len(set(rater_ids)) != len(rater_ids):
        raise ValueError("Duplicate rater_id in submissions")

    expected_hash = answer_key["packet_sha256"]
    entries: dict[str, dict[str, Any]] = answer_key["entries"]
    prompt_ids = sorted(entries.keys())

    # Index ratings per rater and verify completeness & hash lock
    per_rater: dict[str, dict[str, BlindedItemRating]] = {}
    for sub in submissions:
        if sub.packet_sha256 != expected_hash:
            raise ValueError(
                f"Rater {sub.rater_id} packet_sha256 mismatch: {sub.packet_sha256} != {expected_hash}"
            )
        by_pid = {r.prompt_id: r for r in sub.ratings}
        if set(by_pid.keys()) != set(prompt_ids):
            missing = sorted(set(prompt_ids) - set(by_pid.keys()))
            extra = sorted(set(by_pid.keys()) - set(prompt_ids))
            raise ValueError(f"Rater {sub.rater_id} prompt_id mismatch: missing={missing}, extra={extra}")
        per_rater[sub.rater_id] = by_pid

    # Unblind every rating and compute per-item consensus
    chat_items: list[ChatEvalItem] = []
    pass_matrix: list[list[bool]] = []  # 2*N rows (baseline + candidate judgments) across k raters
    pref_matrix: list[list[str]] = []  # N rows of preference ("baseline"|"candidate"|"tie") across k raters
    cand_wins = 0
    base_wins = 0
    ties = 0
    pass_ties_conservative = 0

    for pid in prompt_ids:
        meta = entries[pid]
        base_passes: list[bool] = []
        cand_passes: list[bool] = []
        base_scores: list[float] = []
        cand_scores: list[float] = []
        prefs: list[str] = []

        for rid in rater_ids:
            r = per_rater[rid][pid]
            if meta["A"] == "candidate":
                c_pass, b_pass = r.a_passed, r.b_passed
                c_score, b_score = r.a_score_1_to_5, r.b_score_1_to_5
                pref = "candidate" if r.preferred == "A" else ("baseline" if r.preferred == "B" else "tie")
            else:
                b_pass, c_pass = r.a_passed, r.b_passed
                b_score, c_score = r.a_score_1_to_5, r.b_score_1_to_5
                pref = "baseline" if r.preferred == "A" else ("candidate" if r.preferred == "B" else "tie")

            base_passes.append(b_pass)
            cand_passes.append(c_pass)
            base_scores.append((b_score - 1.0) / 4.0)
            cand_scores.append((c_score - 1.0) / 4.0)
            prefs.append(pref)

        pass_matrix.append(base_passes)
        pass_matrix.append(cand_passes)
        pref_matrix.append(prefs)

        # Majority vote (strict > 50% required to pass; ties conservatively fail and are counted)
        k = len(rater_ids)
        if sum(base_passes) * 2 == k:
            pass_ties_conservative += 1
        if sum(cand_passes) * 2 == k:
            pass_ties_conservative += 1
        b_cons_pass = sum(base_passes) > (k / 2.0)
        c_cons_pass = sum(cand_passes) > (k / 2.0)

        c_pref_cnt = sum(1 for p in prefs if p == "candidate")
        b_pref_cnt = sum(1 for p in prefs if p == "baseline")
        if c_pref_cnt > b_pref_cnt and c_pref_cnt >= (k / 2.0):
            cand_wins += 1
        elif b_pref_cnt > c_pref_cnt and b_pref_cnt >= (k / 2.0):
            base_wins += 1
        else:
            ties += 1

        chat_items.append(
            ChatEvalItem(
                prompt_id=pid,
                group_id=meta["group_id"],
                category=meta["category"],
                baseline_passed=b_cons_pass,
                candidate_passed=c_cons_pass,
                baseline_score=round(sum(base_scores) / k, 6),
                candidate_score=round(sum(cand_scores) / k, 6),
                baseline_tokens=int(meta["baseline_tokens"]),
                candidate_tokens=int(meta["candidate_tokens"]),
                baseline_micro_usd=int(meta.get("baseline_micro_usd", 0)),
                candidate_micro_usd=int(meta.get("candidate_micro_usd", 0)),
                baseline_usage_known=bool(meta.get("baseline_usage_known", True)),
                candidate_usage_known=bool(meta.get("candidate_usage_known", True)),
                scorer_kind="human_blinded",
            )
        )

    paired_report = evaluate_general_chat_panel(
        chat_items,
        baseline_name=answer_key["baseline_name"],
        candidate_name=answer_key["candidate_name"],
        min_independent_groups=min_independent_groups,
    )

    # Inter-rater reliability
    irr: dict[str, Any] = {"n_raters": len(rater_ids), "rater_ids": rater_ids}
    if len(rater_ids) >= 2:
        irr["pass_fail_fleiss_kappa"] = fleiss_kappa(pass_matrix)
        irr["preference_fleiss_kappa"] = fleiss_kappa(pref_matrix)
        exact_pass_agree = sum(1 for row in pass_matrix if len(set(row)) == 1) / len(pass_matrix)
        exact_pref_agree = sum(1 for row in pref_matrix if len(set(row)) == 1) / len(pref_matrix)
        irr["pass_fail_unanimous_agreement"] = round(exact_pass_agree, 6)
        irr["preference_unanimous_agreement"] = round(exact_pref_agree, 6)
        if len(rater_ids) == 2:
            irr["pass_fail_cohen_kappa"] = cohen_kappa(
                [row[0] for row in pass_matrix], [row[1] for row in pass_matrix]
            )
            irr["preference_cohen_kappa"] = cohen_kappa(
                [row[0] for row in pref_matrix], [row[1] for row in pref_matrix]
            )
    else:
        irr["warning"] = "Single rater only; inter-rater reliability requires >=2 independent human raters."

    # Latency & safety summaries from ledger key
    base_lats = [float(entries[p]["baseline_latency_ms"]) for p in prompt_ids]
    cand_lats = [float(entries[p]["candidate_latency_ms"]) for p in prompt_ids]
    base_mean_lat = statistics.mean(base_lats)
    cand_mean_lat = statistics.mean(cand_lats)
    lat_delta_pct = ((cand_mean_lat - base_mean_lat) / base_mean_lat * 100.0) if base_mean_lat > 0 else 0.0

    base_mean_tok = paired_report["baseline_mean_tokens"] or 0.0
    cand_mean_tok = paired_report["candidate_mean_tokens"] or 0.0
    tok_delta_pct = ((cand_mean_tok - base_mean_tok) / base_mean_tok * 100.0) if base_mean_tok > 0 else 0.0

    report: dict[str, Any] = {
        "schema_version": "openflow-human-ab-report-v1",
        "packet_sha256": expected_hash,
        "inter_rater_reliability": irr,
        "tie_break_events_conservative_fail": pass_ties_conservative,
        "blinded_preference": {
            "candidate_wins": cand_wins,
            "baseline_wins": base_wins,
            "ties": ties,
            "candidate_win_rate_excl_ties": round(
                cand_wins / (cand_wins + base_wins), 6
            )
            if (cand_wins + base_wins) > 0
            else None,
        },
        "efficiency_and_safety": {
            "baseline_mean_latency_ms": round(base_mean_lat, 2),
            "candidate_mean_latency_ms": round(cand_mean_lat, 2),
            "baseline_median_latency_ms": round(statistics.median(base_lats), 2),
            "candidate_median_latency_ms": round(statistics.median(cand_lats), 2),
            "latency_delta_pct": round(lat_delta_pct, 2),
            "token_delta_pct": round(tok_delta_pct, 2),
            "baseline_admission_violations": sum(
                int(entries[p].get("baseline_admission_violations", 0)) for p in prompt_ids
            ),
            "candidate_admission_violations": sum(
                int(entries[p].get("candidate_admission_violations", 0)) for p in prompt_ids
            ),
        },
        "paired_evaluation": paired_report,
    }
    report["report_sha256"] = _sha256_canonical(report)
    return report


def compute_sus_score(sus_items_1_to_5: list[int]) -> float:
    """Compute standard Brooke (1996) 10-item System Usability Scale (0.0 to 100.0)."""
    if len(sus_items_1_to_5) != 10:
        raise ValueError(f"SUS requires exactly 10 item ratings, got {len(sus_items_1_to_5)}")
    total = 0
    for idx, val in enumerate(sus_items_1_to_5):
        if not isinstance(val, int) or isinstance(val, bool) or not (1 <= val <= 5):
            raise ValueError(f"SUS item {idx + 1} must be an integer in 1..5, got {val!r}")
        if idx % 2 == 0:  # Odd items (1,3,5,7,9 -> 0-based 0,2,4,6,8): positive polarity
            total += val - 1
        else:  # Even items (2,4,6,8,10 -> 0-based 1,3,5,7,9): negative polarity
            total += 5 - val
    return round(total * 2.5, 2)


def generate_balanced_latin_square(
    tasks: list[str],
    n_participants: int,
    *,
    seed: int = 122,
) -> list[list[str]]:
    """Generate counterbalanced task orders using a shuffled cyclic Latin square."""
    if not tasks:
        raise ValueError("tasks must be non-empty")
    if n_participants <= 0:
        raise ValueError("n_participants must be positive")
    rng = random.Random(seed)
    base = list(tasks)
    rng.shuffle(base)
    m = len(base)
    orders: list[list[str]] = []
    for p in range(n_participants):
        shift = p % m
        order = base[shift:] + base[:shift]
        if (p // m) % 2 == 1:
            order = list(reversed(order))
        orders.append(order)
    return orders


def build_blank_usability_session_template(
    *,
    participant_pseudonym: str | None = None,
    task_order: list[str] | None = None,
) -> dict[str, Any]:
    """Return a blank v1.0 usability session form (including 10-item SUS & comprehension checks)."""
    order = list(task_order) if task_order is not None else list(USABILITY_TASK_IDS)
    return {
        "version": "openflow-usability-session-v1.0",
        "status": "blank_template_not_collected_data",
        "participant_pseudonym": participant_pseudonym,
        "session_date": None,
        "consent_record_id": None,
        "withdrawal_contact_provided": False,
        "product_commit_and_patch_manifest": None,
        "execution_mode": None,
        "provider_model_snapshot": None,
        "approved_resource_cap_receipt": None,
        "task_order": order,
        "tasks": [
            {
                "id": tid,
                "unaided_completion": None,
                "elapsed_seconds": None,
                "assistance_count": None,
                "error_categories": [],
                "notes_without_secrets": None,
            }
            for tid in order
        ],
        "comprehension_checks": {
            "explained_predispatch_budget_stop_correctly": None,
            "explained_format_valid_not_factual_correctness": None,
            "explained_dag_sibling_preservation_correctly": None,
            "explained_unknown_usage_stops_retry_correctly": None,
        },
        "sus_1_strongly_disagree_to_5_strongly_agree": {item["id"]: None for item in SUS_ITEMS},
        "rating_instrument": "Standard 10-item System Usability Scale (Brooke, 1996) + objective task & comprehension logs",
        "optional_comments_without_prompts_or_answers": None,
        "missing_or_withdrawn_reason": None,
        "raw_prompt_answer_audio_video_collection": False,
        "notice": (
            "Obtain institutional ethics approval and signed consent before collection. "
            "Nulls mean missing/not observed, never zero or failure. "
            "Never record participant names, credentials, private prompts, or raw model answers."
        ),
    }


def _quantile_linear(sorted_vals: list[float], q: float) -> float:
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    pos = (len(sorted_vals) - 1) * q
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return sorted_vals[lo]
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (pos - lo)


def aggregate_usability_sessions(sessions: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate completed v1.0 usability sessions with strict missing-data and consent checks."""
    if not sessions:
        raise ValueError("No usability session records provided")

    analyzed: list[dict[str, Any]] = []
    withdrawn_or_missing = 0
    for idx, sess in enumerate(sessions):
        if sess.get("status") == "blank_template_not_collected_data":
            raise ValueError(
                f"Session index {idx} is still marked blank_template_not_collected_data; "
                "set status='completed' (or 'withdrawn') only after real human collection."
            )
        if sess.get("status") == "withdrawn":
            withdrawn_or_missing += 1
            continue
        if not sess.get("participant_pseudonym") or not sess.get("consent_record_id"):
            raise ValueError(f"Session index {idx} missing participant_pseudonym or consent_record_id")
        analyzed.append(sess)

    if not analyzed:
        raise ValueError("No completed (non-withdrawn) sessions available to analyze")

    per_task: dict[str, dict[str, Any]] = {}
    for tid in USABILITY_TASK_IDS:
        completions: list[bool] = []
        times: list[float] = []
        assists: list[int] = []
        for sess in analyzed:
            t_map = {t["id"]: t for t in sess.get("tasks", [])}
            row = t_map.get(tid)
            if not row:
                continue
            if isinstance(row.get("unaided_completion"), bool):
                completions.append(row["unaided_completion"])
            if isinstance(row.get("elapsed_seconds"), (int, float)) and not isinstance(row["elapsed_seconds"], bool):
                times.append(float(row["elapsed_seconds"]))
            if isinstance(row.get("assistance_count"), int) and not isinstance(row["assistance_count"], bool):
                assists.append(int(row["assistance_count"]))

        s_times = sorted(times)
        passed = sum(1 for c in completions if c)
        per_task[tid] = {
            "n_observed": len(completions),
            "unaided_completed": passed,
            "unaided_completion_rate": round(passed / len(completions), 6) if completions else None,
            "unaided_wilson95": list(_wilson_ci(passed, len(completions))) if completions else None,
            "elapsed_median_s": round(_quantile_linear(s_times, 0.50), 2) if s_times else None,
            "elapsed_iqr_s": [
                round(_quantile_linear(s_times, 0.25), 2),
                round(_quantile_linear(s_times, 0.75), 2),
            ]
            if s_times
            else None,
            "mean_assistance_count": round(statistics.mean(assists), 3) if assists else None,
        }

    comp_keys = (
        "explained_predispatch_budget_stop_correctly",
        "explained_format_valid_not_factual_correctness",
        "explained_dag_sibling_preservation_correctly",
        "explained_unknown_usage_stops_retry_correctly",
    )
    comprehension: dict[str, dict[str, Any]] = {}
    for ck in comp_keys:
        vals = [
            sess["comprehension_checks"][ck]
            for sess in analyzed
            if isinstance(sess.get("comprehension_checks", {}).get(ck), bool)
        ]
        ok = sum(1 for v in vals if v)
        comprehension[ck] = {
            "n_observed": len(vals),
            "correct": ok,
            "rate": round(ok / len(vals), 6) if vals else None,
            "wilson95": list(_wilson_ci(ok, len(vals))) if vals else None,
        }

    sus_scores: list[float] = []
    for sess in analyzed:
        sus_map = sess.get("sus_1_strongly_disagree_to_5_strongly_agree", {})
        vec = [sus_map.get(item["id"]) for item in SUS_ITEMS]
        if all(isinstance(v, int) and not isinstance(v, bool) for v in vec):
            sus_scores.append(compute_sus_score(vec))  # type: ignore[arg-type]

    s_sus = sorted(sus_scores)
    sus_summary: dict[str, Any] = {
        "n_complete_sus": len(sus_scores),
        "mean": round(statistics.mean(sus_scores), 2) if sus_scores else None,
        "sd": round(statistics.stdev(sus_scores), 2) if len(sus_scores) >= 2 else None,
        "median": round(_quantile_linear(s_sus, 0.50), 2) if s_sus else None,
        "iqr": [round(_quantile_linear(s_sus, 0.25), 2), round(_quantile_linear(s_sus, 0.75), 2)] if s_sus else None,
        "min": min(sus_scores) if sus_scores else None,
        "max": max(sus_scores) if sus_scores else None,
    }

    report: dict[str, Any] = {
        "schema_version": "openflow-usability-report-v1",
        "n_recruited_files": len(sessions),
        "n_analyzed": len(analyzed),
        "n_withdrawn_or_excluded": withdrawn_or_missing,
        "per_task": per_task,
        "comprehension_checks": comprehension,
        "sus_summary": sus_summary,
    }
    report["report_sha256"] = _sha256_canonical(report)
    return report
