"""Render the v0.74 quality-plus-token claim gate as vector PDF and PNG."""
import subprocess
from pathlib import Path

from reportlab.lib import colors
from reportlab.pdfgen import canvas

ROOT = Path(__file__).resolve().parents[1]
FIGURES = ROOT / "docs/paper/figures"
PDF = FIGURES / "04-token-claim-gate-v074.pdf"
PNG = FIGURES / "04-token-claim-gate-v074.png"


def main() -> None:
    FIGURES.mkdir(parents=True, exist_ok=True)
    page_w, page_h = 1400, 800
    c = canvas.Canvas(str(PDF), pagesize=(page_w, page_h))
    c.setTitle("Figure 4. Paired quality and provider-token claim rule")
    c.setFillColor(colors.HexColor("#142B45"))
    c.setFont("Helvetica-Bold", 34)
    c.drawString(55, 742, "Figure 4. Prespecified paired claim rule")
    c.setFillColor(colors.HexColor("#526273"))
    c.setFont("Helvetica", 19)
    c.drawString(55, 707, "Decision schematic only; no measured test-set effects are available.")

    boxes = [
        (55, 475, 390, 155, ["Quality lower CI > −δ", "Non-inferiority criterion", "Task-clustered pairing"]),
        (505, 475, 390, 155, ["Provider-token upper CI < 0", "Input + output tokens", "Unknown use blocks support"]),
        (955, 475, 390, 155, ["Evidence gates satisfied", "Complete matched grid", "Reviewed hashes and calibration"]),
    ]
    for x, y, w, h, lines in boxes:
        c.setFillColor(colors.HexColor("#F1F6FA"))
        c.setStrokeColor(colors.HexColor("#2B5C83"))
        c.setLineWidth(2)
        c.roundRect(x, y, w, h, 16, fill=1, stroke=1)
        c.setFillColor(colors.HexColor("#142B45"))
        c.setFont("Helvetica-Bold", 20)
        c.drawCentredString(x + w / 2, y + 108, lines[0])
        c.setFont("Helvetica", 18)
        c.drawCentredString(x + w / 2, y + 72, lines[1])
        c.drawCentredString(x + w / 2, y + 42, lines[2])

    target_x, target_y = page_w / 2, 337
    for x, _, w, _, _ in boxes:
        start_x = x + w / 2
        c.setStrokeColor(colors.HexColor("#526273"))
        c.setLineWidth(2)
        c.line(start_x, 475, target_x, target_y + 65)
    c.setFillColor(colors.HexColor("#EAF6F5"))
    c.setStrokeColor(colors.HexColor("#16877F"))
    c.roundRect(230, 230, 940, 112, 18, fill=1, stroke=1)
    c.setFillColor(colors.HexColor("#142B45"))
    c.setFont("Helvetica-Bold", 23)
    c.drawCentredString(target_x, 294, "All conditions pass: claim supported within this frozen workload")
    c.setFont("Helvetica", 19)
    c.drawCentredString(target_x, 261, "Opposing evidence: unsupported; missing evidence: inconclusive")

    c.setFillColor(colors.HexColor("#F1F6FA"))
    c.setStrokeColor(colors.HexColor("#2B5C83"))
    c.roundRect(155, 90, 1090, 90, 14, fill=1, stroke=1)
    c.setFillColor(colors.HexColor("#142B45"))
    c.setFont("Helvetica", 19)
    c.drawCentredString(target_x, 143, "Current evidence: inconclusive; development stopped before fitting or test access.")
    c.setFillColor(colors.HexColor("#526273"))
    c.setFont("Helvetica", 15)
    c.drawString(55, 43, "Source: research/analysis.py and candidate protocol v0.1; no test outcomes or dollar claims.")
    c.save()
    poppler = "/Users/jubayer/.cache/codex-runtimes/codex-primary-runtime/dependencies/native/poppler/poppler/bin/pdftoppm"
    subprocess.run([poppler, "-f", "1", "-l", "1", "-png", "-r", "120", str(PDF), str(PNG.with_suffix(""))],
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    generated = PNG.with_name(PNG.stem + "-1.png")
    generated.replace(PNG)


if __name__ == "__main__":
    main()
