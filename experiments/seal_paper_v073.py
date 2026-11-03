"""Copy render/source tools and seal evidence hashes for the v0.73 review package."""
import hashlib
import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = Path("/Users/jubayer/Documents/Codex/2026-10-13/he/outputs/ComputeFlow-v0.73")


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> None:
    tools = OUT / "evidence/tools"
    tools.mkdir(exist_ok=True)
    for name in ("build_paper_v073.py", "render_paper_v073.py", "diagnose_nvidia_provider.py"):
        shutil.copy2(ROOT / "experiments" / name, tools / name)

    files = sorted(
        p for p in OUT.rglob("*")
        if p.is_file() and p.name not in {"SHA256SUMS.json", "PACKAGE_RECEIPT.json"}
    )
    checksums = {str(p.relative_to(OUT)): digest(p) for p in files}
    (OUT / "SHA256SUMS.json").write_text(json.dumps(checksums, indent=2, sort_keys=True) + "\n")
    receipt = {
        "revision": "0.73",
        "prepared_on": "2026-10-14",
        "status": "independent_review_draft_not_frozen",
        "references": 43,
        "diagnostic_calls": 4,
        "paid_openai_calls": 0,
        "paid_groq_calls": 0,
        "main_study_results": "pending",
        "pdf_pages": 17,
        "files_sha256": digest(OUT / "SHA256SUMS.json"),
        "paper_sha256": digest(OUT / "COMPUTEFLOW_PAPER_v0.73.md"),
        "pdf_sha256": digest(OUT / "COMPUTEFLOW_PAPER_v0.73.pdf"),
        "review_plan_sha256": digest(OUT / "INDEPENDENT_REVIEW_PLAN_v0.73.md"),
    }
    (OUT / "PACKAGE_RECEIPT.json").write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n")
    print(json.dumps(receipt, indent=2))


if __name__ == "__main__":
    main()
