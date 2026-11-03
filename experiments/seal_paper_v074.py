"""Copy build/render tools and seal evidence hashes for the v0.74 review package."""
import hashlib
import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = Path("/Users/jubayer/Documents/Codex/2026-10-13/he/outputs/ComputeFlow-v0.74")


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> None:
    tools = OUT / "evidence/tools"
    tools.mkdir(exist_ok=True)
    for name in ("build_paper_v074.py", "render_paper_v074.py", "render_token_claim_gate_v074.py",
                 "seal_protocol_candidate_v01.py", "seal_paper_v074.py", "diagnose_nvidia_provider.py"):
        shutil.copy2(ROOT / "experiments" / name, tools / name)

    files = sorted(
        p for p in OUT.rglob("*")
        if p.is_file() and p.name not in {"SHA256SUMS.json", "PACKAGE_RECEIPT.json"}
    )
    checksums = {str(p.relative_to(OUT)): digest(p) for p in files}
    (OUT / "SHA256SUMS.json").write_text(json.dumps(checksums, indent=2, sort_keys=True) + "\n")
    receipt = {
        "revision": "0.74",
        "prepared_on": "2026-10-14",
        "status": "independent_review_candidate_protocol_not_frozen",
        "references": 43,
        "diagnostic_calls": 4,
        "development_calls": 4,
        "development_complete": False,
        "fitted_quality_artifact_sha256": None,
        "paired_variance_estimate": None,
        "power_decision": None,
        "paid_openai_calls": 0,
        "paid_groq_calls": 0,
        "official_test_calls": 0,
        "main_study_results": "not run; development and power gate incomplete",
        "pdf_pages": 17,
        "files_sha256": digest(OUT / "SHA256SUMS.json"),
        "paper_sha256": digest(OUT / "COMPUTEFLOW_PAPER_v0.74.md"),
        "pdf_sha256": digest(OUT / "COMPUTEFLOW_PAPER_v0.74.pdf"),
        "review_plan_sha256": digest(OUT / "INDEPENDENT_REVIEW_PLAN_v0.74.md"),
        "protocol_candidate_sha256": digest(OUT / "evidence/confirmatory/CONFIRMATORY_PROTOCOL_v0.1.md"),
        "protocol_candidate_frozen": False,
    }
    (OUT / "PACKAGE_RECEIPT.json").write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n")
    print(json.dumps(receipt, indent=2))


if __name__ == "__main__":
    main()
