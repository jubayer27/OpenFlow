"""Render v0.75 with readable equations and measured development visuals."""
import hashlib
import html
import json
import re
import shutil
import subprocess
import types
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import landscape, letter
from reportlab.pdfgen import canvas

ROOT = Path(__file__).resolve().parents[1]
OUT = Path("/Users/jubayer/Documents/Codex/2026-10-13/he/outputs/ComputeFlow-v0.75")
POPPLER = "/Users/jubayer/.cache/codex-runtimes/codex-primary-runtime/dependencies/native/poppler/poppler/bin/pdftoppm"


def math_markup(expression):
    expression = re.sub(r"\\(?:mathrm|widehat)\{([^{}]*)\}", r"\1", expression)
    expression = re.sub(r"\\overline\{([^{}]*)\}", r"mean(\1)", expression)
    # The manuscript uses two simple fractions; parse balanced braces rather than dropping them.
    def group(text, start):
        if text[start] != "{":
            raise ValueError("Unsupported equation group")
        depth = 1
        end = start + 1
        while end < len(text) and depth:
            depth += (text[end] == "{") - (text[end] == "}")
            end += 1
        if depth:
            raise ValueError("Unbalanced equation")
        return text[start+1:end-1], end

    while "\\frac" in expression:
        start = expression.index("\\frac")
        numerator, end = group(expression, start + len("\\frac"))
        denominator, end = group(expression, end)
        expression = expression[:start] + f"({numerator})/({denominator})" + expression[end:]
    for token, value in ((r"\left", ""), (r"\right", ""), (r"\mid", " | "),
                         (r"\lceil", "ceil("), (r"\rceil", ")"),
                         (r"\lambda", "lambda"), (r"\Delta", "Delta"),
                         (r"\sum", "sum"), (r"\qquad", " BREAK ")):
        expression = expression.replace(token, value)
    if re.search(r"\\[A-Za-z]", expression):
        raise ValueError("Unrendered equation command: " + expression)
    expression = html.escape(expression)
    expression = re.sub(r"_\{([^{}]*)\}|_([A-Za-z0-9])", lambda m: "<sub>" + (m[1] or m[2]) + "</sub>", expression)
    expression = re.sub(r"\^\{([^{}]*)\}|\^([A-Za-z0-9])", lambda m: "<super>" + (m[1] or m[2]) + "</super>", expression)
    expression = expression.replace("lambda", "&#955;").replace("Delta", "&#916;")
    expression = expression.replace(" BREAK ", "<br/>")
    return expression


def paired_figure():
    metrics_path = ROOT / "experiments/runs/nvidia-development-v6/DEVELOPMENT_METRICS.json"
    metrics = json.loads(metrics_path.read_text())
    paired = metrics["paired_development_contrast"]
    temporary = OUT / "tmp/pdfs"
    temporary.mkdir(parents=True, exist_ok=True)
    pdf = temporary / "paired-development.pdf"
    c = canvas.Canvas(str(pdf), pagesize=landscape(letter))
    c.setTitle("Exploratory paired development effects")
    c.setFillColor(colors.HexColor("#142B45"))
    c.setFont("Helvetica-Bold", 20)
    c.drawString(48, 562, "Fresh paired development effects")
    c.setFont("Helvetica", 10)
    c.setFillColor(colors.HexColor("#526273"))
    c.drawString(48, 541, "100 independent GSM8K-source-training tasks; fresh provider draws per policy; development only")
    for y, field, multiplier, title, unit in (
            (360, "quality", 100, "Task-success difference", "percentage points"),
            (155, "provider_tokens", 1, "Provider-reported token difference", "tokens per scheduled task")):
        effect = paired[field]
        low, high = [v * multiplier for v in effect["ci"]]
        value = effect["delta"] * multiplier
        lower, upper = min(low, 0), max(high, 0)
        padding = max((upper-lower)*.25, 1 if field == "quality" else 10)
        lower -= padding
        upper += padding
        def x(v, lower=lower, upper=upper):
            return 110 + 560 * (v-lower)/(upper-lower)
        c.setFillColor(colors.HexColor("#142B45"))
        c.setFont("Helvetica-Bold", 13)
        c.drawString(48, y+96, title)
        c.setFont("Helvetica", 11)
        c.drawString(48, y+73, f"ComputeFlow - static: {value:+.2f}; exploratory 95% interval [{low:+.2f}, {high:+.2f}]")
        c.setStrokeColor(colors.HexColor("#CDD7E0"))
        c.setLineWidth(1)
        c.line(110, y-15, 670, y-15)
        c.setDash(3, 3)
        c.line(x(0), y-15, x(0), y+48)
        c.setDash()
        c.setStrokeColor(colors.HexColor("#16877F"))
        c.setFillColor(colors.HexColor("#16877F"))
        c.setLineWidth(3)
        c.line(x(low), y+22, x(high), y+22)
        c.line(x(low), y+15, x(low), y+29)
        c.line(x(high), y+15, x(high), y+29)
        c.circle(x(value), y+22, 5, fill=1, stroke=0)
        c.setFillColor(colors.HexColor("#526273"))
        c.setFont("Helvetica", 9)
        for index in range(5):
            tick = lower + (upper-lower)*index/4
            c.drawCentredString(x(tick), y-32, f"{tick:.1f}")
        c.drawCentredString(390, y-51, unit)
    c.setFillColor(colors.HexColor("#7A4B26"))
    c.setFont("Helvetica", 9)
    c.drawString(48, 43, "No official-test result, non-inferiority conclusion, dollar savings or published-method superiority is inferred.")
    c.setFillColor(colors.HexColor("#526273"))
    c.setFont("Helvetica", 7)
    c.drawString(48, 28, "Source metrics SHA256: " + hashlib.sha256(metrics_path.read_bytes()).hexdigest())
    c.save()
    subprocess.run([POPPLER, "-singlefile", "-png", "-r", "150", str(pdf),
                    str(OUT / "figures/08-paired-development")], check=True, stderr=subprocess.DEVNULL)


def main():
    # Regenerate the current gate illustration without modifying historical figures.
    gate = types.ModuleType("gate_v075")
    gate.__file__ = str(ROOT / "experiments/render_token_claim_gate_v074.py")
    text = Path(gate.__file__).read_text().replace("v074", "v075")
    text = text.replace("Current evidence: inconclusive; development stopped before fitting or test access.",
                        "Official-test evidence: unavailable; exact freeze and independent review remain open.")
    exec(compile(text, gate.__file__, "exec"), gate.__dict__)  # noqa: S102 -- trusted local renderer, no model text
    gate.main()
    render = types.ModuleType("renderer_v075")
    render.__file__ = str(ROOT / "experiments/render_paper_v074.py")
    text = Path(render.__file__).read_text().replace("v0.74", "v0.75").replace("v074", "v075")
    text = text.replace("palette[i]", "('#4F78A8' if 'gpt-oss' in row['model'] else '#159A92' if 'lightning' in row['model'] else '#BB7B36')")
    start = text.index("            raw=' '.join(formula)")
    end = text.index("        if line.startswith('>'):", start)
    text = text[:start] + ("            raw=' '.join(formula)\n"
        "            story.append(Paragraph('<b>Equation:</b> '+math_markup(raw),styles['Body']));continue\n") + text[end:]
    render.__dict__["math_markup"] = math_markup
    exec(compile(text, render.__file__, "exec"), render.__dict__)  # noqa: S102 -- trusted local renderer, no model text
    original_clean = render.clean_markup
    def clean(value):
        result = original_clean(value)
        return re.sub(r"\$([A-Za-z\\][^$\n]*?)\$", lambda m: math_markup(m[1]), result)
    render.clean_markup = clean
    render.render_figures()
    paired_figure()
    pdf = render.render_manuscript()
    shutil.copy2(ROOT / "docs/paper/figures/04-token-claim-gate-v075.png", OUT / "figures")
    subprocess.run([POPPLER, "-f", "1", "-l", "3", "-png", "-r", "90", str(pdf),
                    str(OUT / "paper-preview")], check=True, stderr=subprocess.DEVNULL)
    print(json.dumps({"paper_pdf": str(pdf), "figure": str(OUT / "figures/08-paired-development.png")}))


if __name__ == "__main__":
    main()
