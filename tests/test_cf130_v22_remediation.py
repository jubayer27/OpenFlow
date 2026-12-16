"""CF-130 comprehensive regression & programmatic receipt-verification tests for OpenFlow v2.2."""

from __future__ import annotations

import json
import re
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

from computeflow.adaptive_policy import AdaptiveConformalPolicy
from computeflow.api import app, get_experiments, get_service, get_store, get_workflow_proxy
from computeflow.contracts import ModelDescriptor, Usage
from computeflow.live_provider import StreamBudgetGuard
from computeflow.policies import ensure_defaults
from computeflow.provider import ProviderObservation
from computeflow.storage import Store
from computeflow.verifiers import verify_prompt_code_examples
from computeflow.workflow_proxy import WorkflowProxy

ROOT = Path(__file__).resolve().parents[1]
MD_V22 = ROOT / "docs/paper/COMPUTEFLOW_PAPER_v2.2.md"
TEX_V22 = ROOT / "paper/manuscript/computeflow_manuscript_v2.2.tex"
TEX_SYNCED = ROOT / "paper/manuscript/computeflow_manuscript.tex"
BIB_V22 = ROOT / "paper/references_v2.2.bib"
DOCX_V22 = ROOT / "docs/paper/COMPUTEFLOW_PAPER_v2.2.docx"
PDF_V22 = ROOT / "docs/paper/COMPUTEFLOW_PAPER_v2.2.pdf"
R9_JSON = ROOT / "experiments/models/cf130-aci-http-langgraph-r9/cf130_r9_report.json"
PG_JSON = ROOT / "docs/CF130_POSTGRES_0006_VERIFICATION_2026-12-01.json"
FB_R7_JSON = ROOT / "experiments/models/multidomain-feasible-audit-r7/feasible_fallback_r7_report.json"


def _clear_api_caches() -> None:
    get_experiments.cache_clear()
    get_service.cache_clear()
    get_store.cache_clear()
    get_workflow_proxy.cache_clear()


def _test_model() -> ModelDescriptor:
    return ModelDescriptor(
        id="local:qwen-small",
        provider="local",
        provider_model_id="qwen3.5:0.8b",
        tier="small",
        context_limit=8192,
        output_limit=1024,
        input_micro_usd_per_1k=0,
        output_micro_usd_per_1k=0,
        price_snapshot_id="cf130-test",
        synthetic=True,
        supports_tools=True,
    )


def test_vcode_blocks_dataclasses_typing_and_operator_escapes() -> None:
    # 1. dataclasses.sys escape must be blocked by AST sandbox
    prompt_dc = "Write foo(x).\n>>> foo(1)\n1\n"
    code_dc = "import dataclasses\ndef foo(x):\n    return len(dataclasses.sys.modules)\n"
    passed_dc, reason_dc = verify_prompt_code_examples(prompt_dc, code_dc)
    assert passed_dc is None and reason_dc == "unsafe_import_skipped"

    # 2. operator.attrgetter escape must be blocked by AST sandbox
    code_op = "import operator\ndef foo(x):\n    return operator.attrgetter('__class__')(x)\n"
    passed_op, reason_op = verify_prompt_code_examples(prompt_dc, code_op)
    assert passed_op is None and reason_op == "unsafe_import_skipped"

    # 3. typing.sys attribute access must be blocked by AST sandbox
    code_tp = "import typing\ndef foo(x):\n    return len(typing.sys.modules)\n"
    passed_tp, reason_tp = verify_prompt_code_examples(prompt_dc, code_tp)
    assert passed_tp is None and reason_tp == "unsafe_import_skipped"

    # 4. Legitimate typing annotation + math leaf import MUST pass cleanly!
    prompt_ok = "Write add_sq(xs).\n>>> add_sq([1, 2, 3])\n14\n"
    code_ok = (
        "from typing import List\nimport math\n"
        "def add_sq(xs: List[int]) -> int:\n"
        "    return int(sum(math.pow(v, 2) for v in xs))\n"
    )
    passed_ok, reason_ok = verify_prompt_code_examples(prompt_ok, code_ok)
    assert passed_ok is True, reason_ok


def test_two_tier_aci_gibbs_candes_soft_absorption_and_severe_lockout() -> None:
    acp = AdaptiveConformalPolicy(
        window_size=32,
        risk_alpha=0.05,
        ewma_decay=0.80,
        clean_streak_to_recover=4,
        aci_step_gamma=0.05,
        severe_exceedance_tokens=100,
    )
    provider = "groq:gpt-oss-20b"
    # 1. Warm up with clean calls (2 clean calls, mirroring early cloud arrival like r6c cf125c-d4-02)
    for _ in range(2):
        acp.observe(provider, reserved_tokens=648, actual_tokens=500, base_reserved_tokens=648)

    # 2. Mild +24 tok Harmony-template underestimate (<= severe_exceedance_tokens=100):
    #    MUST lower adaptive_alpha_t below conformal_alpha and raise buffer >= 24 WITHOUT lockout!
    d_mild = acp.observe(provider, reserved_tokens=648, actual_tokens=672, base_reserved_tokens=648)
    assert d_mild.conformal_token_buffer >= 24
    assert d_mild.policy == "budgeted_continuation"
    assert d_mild.adaptive_alpha_t < acp.conformal_alpha

    # 3. Severe +442 tok billing-drift fault (> 100): MUST immediately trigger Tier-2 lockout!
    d_sev = acp.observe(provider, reserved_tokens=340, actual_tokens=782, base_reserved_tokens=316)
    assert d_sev.policy == "global_halt"
    assert d_sev.conformal_token_buffer >= 442


def test_selective_stream_budget_guard_preserves_normal_and_aborts_thinking() -> None:
    # Selective guard: aborts runaway unclosed <think> when output_chars == 0
    g_think = StreamBudgetGuard(max_output_tokens=16, chars_per_token=3.2, preempt_only_unclosed_thinking=True)
    assert g_think.observe(reasoning_piece="x" * 20) is False
    assert g_think.observe(reasoning_piece="x" * 60) is True
    assert g_think.preempted is True

    # Selective guard: NEVER aborts normal visible answers even past max_output_tokens
    g_vis = StreamBudgetGuard(max_output_tokens=16, chars_per_token=3.2, preempt_only_unclosed_thinking=True)
    assert g_vis.observe(content_piece="Normal visible prose " * 20) is False
    assert g_vis.preempted is False

    # Non-selective guard: clip_content_piece trims pre-emission and tool_args_piece is counted
    g_strict = StreamBudgetGuard(max_output_tokens=10, chars_per_token=3.0, preempt_only_unclosed_thinking=False)
    clipped = g_strict.clip_content_piece("a" * 100)
    assert len(clipped) == 30
    assert g_strict.observe(tool_args_piece='{"k":"' + "v" * 40 + '"}') is True


def test_workflow_proxy_6d_sse_409_mismatch_and_durable_reload(tmp_path: Path, monkeypatch) -> None:
    db_url = f"sqlite:///{tmp_path / 'cf130_proxy.db'}"
    monkeypatch.setenv("COMPUTEFLOW_DATABASE_URL", db_url)
    _clear_api_caches()
    m = _test_model()

    async def stream_upstream(
        model, messages, max_tokens, tools, tool_choice, stream, preempt_tokens, *, on_delta=None, preempt_only_unclosed_thinking=False
    ):
        text = str(messages[-1].content)
        if "PREEMPT" in text:
            return ProviderObservation("partial", None, "length", "stream_preempted_budget_cap", reported_model_id=model.provider_model_id)
        if "OVERAGE" in text:
            return ProviderObservation("big", Usage(input_tokens=50, output_tokens=900), "stop", reported_model_id=model.provider_model_id)
        if on_delta is not None:
            await on_delta("hello ")
            await on_delta("world")
        return ProviderObservation("hello world", Usage(input_tokens=15, output_tokens=10), "stop", reported_model_id=model.provider_model_id)

    store = get_store()
    ensure_defaults(store)
    proxy = WorkflowProxy(store, upstream=stream_upstream, models=(m,))
    monkeypatch.setattr("computeflow.api.get_workflow_proxy", lambda: proxy)

    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        # 1. Real SSE stream: true returns text/event-stream with chunks and [DONE]
        r_sse = client.post(
            "/v1/workflow-proxy/chat/completions",
            headers={"X-OpenFlow-Workflow-Id": "wf-sse-1", "X-OpenFlow-Budget-Tokens": "1000"},
            json={"model": "qwen3.5:0.8b", "messages": [{"role": "user", "content": "hi"}], "max_tokens": 50, "stream": True},
        )
        assert r_sse.status_code == 200
        assert "text/event-stream" in r_sse.headers["content-type"]
        assert "chat.completion.chunk" in r_sse.text
        assert "data: [DONE]" in r_sse.text

        # 2. HTTP 409 when incoming budget headers mutate persisted workflow budget
        r_409 = client.post(
            "/v1/workflow-proxy/chat/completions",
            headers={"X-OpenFlow-Workflow-Id": "wf-sse-1", "X-OpenFlow-Budget-Tokens": "2000"},
            json={"model": "qwen3.5:0.8b", "messages": [{"role": "user", "content": "hi"}], "max_tokens": 50},
        )
        assert r_409.status_code == 409
        assert r_409.json()["error"]["code"] == "workflow_budget_mismatch"

        # 3. 6D tool-call cap (0) blocks tool request with a non-retryable 402 tool_budget_exhausted
        r_tool = client.post(
            "/v1/workflow-proxy/chat/completions",
            headers={
                "X-OpenFlow-Workflow-Id": "wf-tool-0",
                "X-OpenFlow-Budget-Tokens": "1000",
                "X-OpenFlow-Budget-Tool-Calls": "0",
            },
            json={
                "model": "qwen3.5:0.8b",
                "messages": [{"role": "user", "content": "use tool"}],
                "tools": [{"type": "function", "function": {"name": "calc", "parameters": {"type": "object"}}}],
            },
        )
        assert r_tool.status_code == 402
        assert r_tool.headers["x-should-retry"] == "false"
        assert r_tool.json()["error"]["code"] == "tool_budget_exhausted"

        # 4. Preempted stream returns clean HTTP 200 (finish_reason="length"), not 502
        r_pre = client.post(
            "/v1/workflow-proxy/chat/completions",
            headers={
                "X-OpenFlow-Workflow-Id": "wf-pre-1",
                "X-OpenFlow-Budget-Tokens": "1000",
                "X-OpenFlow-Preempt-Tokens": "32",
                "X-OpenFlow-Preempt-Settle": "cap",
            },
            json={"model": "qwen3.5:0.8b", "messages": [{"role": "user", "content": "PREEMPT"}], "max_tokens": 50},
        )
        assert r_pre.status_code == 200
        assert r_pre.json()["choices"][0]["finish_reason"] == "length"
        assert r_pre.json()["openflow"]["preempted"] is True

        # 5. Non-tautological held_within_budget_strict turns False when overage exceeds budget
        r_ov = client.post(
            "/v1/workflow-proxy/chat/completions",
            headers={"X-OpenFlow-Workflow-Id": "wf-ov-1", "X-OpenFlow-Budget-Tokens": "500"},
            json={"model": "qwen3.5:0.8b", "messages": [{"role": "user", "content": "OVERAGE"}], "max_tokens": 50},
        )
        assert r_ov.status_code == 200

        # 6. Durable restart reload: a brand-new WorkflowProxy(Store(db_url)) inspects both workflows cleanly!
        fresh_proxy = WorkflowProxy(Store(db_url), models=(m,))
        insp_sse = fresh_proxy.inspect_workflow("wf-sse-1")
        assert insp_sse is not None
        assert insp_sse["invariant"]["held_within_budget_strict"] is True

        insp_ov = fresh_proxy.inspect_workflow("wf-ov-1")
        assert insp_ov is not None
        assert insp_ov["invariant"]["held_within_budget_strict"] is False
        fresh_proxy.store.engine.dispose()
    store.engine.dispose()
    _clear_api_caches()


def test_v22_manuscript_and_bibtex_programmatic_receipt_audit() -> None:
    md = MD_V22.read_text(encoding="utf-8")
    tex = TEX_V22.read_text(encoding="utf-8")
    bib = BIB_V22.read_text(encoding="utf-8")
    r9 = json.loads(R9_JSON.read_text(encoding="utf-8"))
    pg = json.loads(PG_JSON.read_text(encoding="utf-8"))
    fb = json.loads(FB_R7_JSON.read_text(encoding="utf-8"))

    # 1. Archival & single-column hygiene
    assert r"\documentclass[11pt,a4paper]{article}" in tex
    assert "IEEEtran" not in tex.split(r"\bibliographystyle")[0]
    assert TEX_SYNCED.exists() and r"\documentclass[11pt,a4paper]{article}" in TEX_SYNCED.read_text(encoding="utf-8")
    assert (ROOT / "paper/manuscript/archive/computeflow_ieee_tran_v1.4_archived.tex").exists()
    assert (ROOT / "paper/manuscript/archive/computeflow_manuscript_v1.5_archived.tex").exists()

    # 2. All 44 BibTeX entries parse & all LaTeX citations resolve 100%
    bib_keys = set(re.findall(r"@\w+\{([^,]+),", bib))
    assert len(bib_keys) == 44
    for required_key in (
        "vovk2005algorithmic",
        "gibbs2021adaptive",
        "angelopoulos2024conformal",
        "quach2024conformal",
        "muennighoff2025s1",
        "berriai2026litellm",
    ):
        assert required_key in bib_keys
    cited_keys: set[str] = set()
    for grp in re.findall(r"\\cite\{([^}]+)\}", tex):
        for k in grp.split(","):
            cited_keys.add(k.strip())
    assert cited_keys.issubset(bib_keys), f"Unresolved LaTeX cites: {cited_keys - bib_keys}"
    assert len(cited_keys) == 44, f"Unused BibTeX keys: {bib_keys - cited_keys}"

    # 3. Intact IEEE venue titles in Markdown References [25]-[35] (no naive stripping!)
    refs_section = md.split("## References", 1)[1]
    assert "IEEE Transactions on Mobile Computing" in refs_section
    assert "IEEE INFOCOM 2026" in refs_section
    assert "*et al.*" not in refs_section

    # 4. Every figure referenced in .tex exists as PDF
    for fig_rel in re.findall(r"\\includegraphics\[[^\]]*\]\{([^}]+)\}", tex):
        fig_path = (TEX_V22.parent / fig_rel).resolve()
        assert fig_path.exists(), f"Missing figure PDF: {fig_path}"

    # 5. Programmatic receipt verification across r9, PG 0006, and Table 2 P90 tails
    assert pg["alembic_head_revision"] == "0006"
    assert pg["tests_passed"] == 4
    assert "PostgreSQL 16.15" in md and "PostgreSQL~16.15" in tex

    mc_aci = r9["part_a_two_tier_aci_replay"]["r6_200perm_monte_carlo"]["two_tier_aci_lag0"]
    assert f"{mc_aci['mean_completions']:.2f}" in md and f"{mc_aci['mean_completions']:.2f}" in tex
    assert f"{mc_aci['pareto_gain_over_static_mixture_completions']:.2f}" in md
    assert f"{r9['part_c_selective_sse_preemption']['runaway_thinking_cohort']['selective_latency_reduction_pct_vs_unbounded']:.1f}%" in md
    assert f"{r9['part_c_selective_sse_preemption']['normal_visible_cohort']['selective_visible_char_retention_pct']:.1f}%" in md
    assert f"{r9['part_c_selective_sse_preemption']['normal_visible_cohort']['naive_visible_char_retention_pct']:.1f}%" in md

    # Verify Table 2 corrected P90 tail values against feasible_fallback_r7_report.json
    c750 = fb["sweep_final"]["cap_750"]
    assert c750["cheapest_token_feasible"]["post_hoc_archive_p90_exceedances"] == 4
    assert c750["cheapest_cost_feasible"]["post_hoc_archive_p90_exceedances"] == 5
    assert c750["train_prior_feasible"]["post_hoc_archive_p90_exceedances"] == 7
    assert "| `4` / `5` |" in md and "4 / 5" in tex
    assert "| `7` |" in md
    assert "| `1` / `3` / `1` |" in md and "1 / 3 / 1" in tex
    assert "| `2` / `2` / `2` |" in md and "2 / 2 / 2" in tex
    assert "| `47` / `22` / `20` |" in md and "47 / 22 / 20" in tex

    # Verify Table 6 corrected Groq reasoning mean (180.5, not 204.2) and zero mixed-unit "448 live"
    assert "180.5" in md and "180.5" in tex
    assert "204.2" not in md and "204.2" not in tex
    assert "448 live" not in md.lower() and "448 live" not in tex.lower()

    # 6. Verify single-column DOCX & PDF artifacts
    assert DOCX_V22.exists() and PDF_V22.exists()
    assert PDF_V22.read_bytes()[:5] == b"%PDF-"
    assert (ROOT / "paper/manuscript/COMPUTEFLOW_PAPER_v2.2.pdf").read_bytes() == PDF_V22.read_bytes()
    assert (ROOT / "paper/manuscript/COMPUTEFLOW_PAPER_v2.2.docx").read_bytes() == DOCX_V22.read_bytes()
    with zipfile.ZipFile(DOCX_V22, "r") as zf:
        doc_xml = zf.read("word/document.xml").decode("utf-8")
        assert "\\text" not in doc_xml and "\\frac" not in doc_xml
