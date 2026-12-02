"""Render a stored verification report as Markdown or standalone HTML.

Every number rendered here comes from the persisted comparison JSON, which in
turn comes from the run's metrics.json and quotes parsed from the PDF.
"""

from __future__ import annotations

import html
from typing import Any

STATUS_TEXT = {
    "REPRODUCED": "Reproduced",
    "PARTIALLY_REPRODUCED": "Partially reproduced",
    "NOT_REPRODUCED": "Not reproduced",
    "SETUP_MISMATCH": "Setup mismatch (not directly comparable)",
    "REFERENCE_UNAVAILABLE": "Reference unavailable",
    "BLOCKED": "Blocked",
}


def _pct(value: float | None, places: int = 2) -> str:
    return "n/a" if value is None else f"{value:.{places}f}%"


def _pages(evidence: dict[str, Any]) -> str:
    start, end = evidence.get("page_start"), evidence.get("page_end")
    if start is None:
        return evidence.get("section_heading", "")
    span = f"p. {start}" if start == end or end is None else f"pp. {start}-{end}"
    return f"{evidence.get('section_heading', '')}, {span}"


def render_markdown(report: dict[str, Any]) -> str:
    """Return the report as GitHub-flavoured Markdown."""
    comparison = report["comparison"]
    measured = comparison.get("measured") or {}
    run = report["run"]
    lines = [
        "# Paper2Product verification report",
        "",
        f"**Paper:** {report['paper']['title']}  ",
        f"**Run:** `{run['run_id']}` ({run['mode']} run, finished {run['finished_at']})  ",
        f"**Verdict:** {STATUS_TEXT.get(comparison['status'], comparison['status'])} - "
        f"score {comparison['score'] if comparison['score'] is not None else 'n/a'}/100, "
        f"confidence {comparison['confidence']}  ",
        f"**Extraction:** {report['extraction']['method']} "
        f"(confidence {report['extraction']['confidence_level']}, {report['extraction']['claims']} claims)",
        "",
        "## Measured result",
        "",
        f"- Test accuracy: {_pct(measured.get('test_accuracy_percent'))} "
        f"on {measured.get('test_samples')} test examples",
        f"- Test error: {_pct(measured.get('test_error_percent'))} ({measured.get('conversion')})",
        f"- Training examples: {measured.get('training_samples')}, epochs: {measured.get('epochs')}, "
        f"device: {measured.get('device')}",
        "",
    ]
    if comparison.get("claims"):
        lines += [
            "## Claims compared",
            "",
            "| Claim | Paper error | Paper accuracy | Our error | Gap (pp) | Status | Score |",
            "| --- | --- | --- | --- | --- | --- | --- |",
        ]
        for claim in comparison["claims"]:
            ref = claim["reference"]
            lines.append(
                f"| {claim['label']} | {_pct(ref['error_percent'])} | {_pct(ref['accuracy_percent'])} | "
                f"{_pct(measured.get('test_error_percent'))} | {claim['gap_pp']:.2f} | "
                f"{STATUS_TEXT[claim['status']]} | {claim['score']:.2f} |"
            )
        lines.append("")
        for claim in comparison["claims"]:
            ref = claim["reference"]
            components = claim["score_components"]
            lines += [
                f"### {claim['label']}",
                "",
                f"> {ref['evidence']['quote']}",
                f"> - *{_pages(ref['evidence'])}*",
                "",
                f"- Conversion: {ref['conversion']}",
                f"- {claim['rationale']}",
                f"- Score = 60% x {components['metric_similarity']:.3f} (metric) + 25% x "
                f"{components['setup_similarity']:.3f} (setup, {claim['setup']['matched']}/"
                f"{claim['setup']['checked']} checks match) + 15% x "
                f"{components['evidence_quality']:.3f} (evidence) = **{claim['score']:.2f}**",
                f"- Setup differences: {', '.join(claim['setup']['differences']) or 'none'}",
                "",
            ]
    else:
        lines += ["## Claims compared", "", comparison.get("rationale", ""), ""]
    lines += ["## Verification", ""]
    for heading, items in comparison.get("verification", {}).items():
        lines.append(f"**{heading.title()}**")
        lines.append("")
        lines += [f"- {item}" for item in items] or ["- none"]
        lines.append("")
    lines += [
        "## Run artefacts",
        "",
        *[f"- {name}: `{path}`" for name, path in report.get("artifacts", {}).items()],
        "",
        "_Every number above is read from the run's metrics.json or parsed from a quoted "
        "sentence of the PDF; nothing is filled in from memory._",
        "",
    ]
    return "\n".join(lines)


def render_html(report: dict[str, Any]) -> str:
    """Return a standalone printable HTML page for the report."""
    comparison = report["comparison"]
    measured = comparison.get("measured") or {}
    esc = html.escape
    rows = "".join(
        f"<tr><td>{esc(c['label'])}</td><td>{_pct(c['reference']['error_percent'])}</td>"
        f"<td>{_pct(c['reference']['accuracy_percent'])}</td>"
        f"<td>{_pct(measured.get('test_error_percent'))}</td><td>{c['gap_pp']:.2f}</td>"
        f"<td>{esc(STATUS_TEXT[c['status']])}</td><td>{c['score']:.2f}</td></tr>"
        for c in comparison.get("claims", [])
    )
    quotes = "".join(
        f"<blockquote>{esc(c['reference']['evidence']['quote'])}"
        f"<cite>{esc(_pages(c['reference']['evidence']))}</cite></blockquote>"
        for c in comparison.get("claims", [])
    )
    verification = "".join(
        f"<h3>{esc(h.title())}</h3><ul>{''.join(f'<li>{esc(i)}</li>' for i in items)}</ul>"
        for h, items in comparison.get("verification", {}).items()
    )
    score = comparison["score"]
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Paper2Product report - {esc(report['paper']['title'])}</title>
<style>
body{{font:15px/1.55 system-ui,-apple-system,"Segoe UI",sans-serif;color:#1c2430;max-width:860px;margin:32px auto;padding:0 20px}}
h1{{font-size:22px;margin:0 0 4px}} h2{{font-size:17px;margin-top:28px;border-bottom:1px solid #e3e7ee;padding-bottom:4px}}
h3{{font-size:14px;margin:16px 0 6px}} .muted{{color:#5b6675}} table{{border-collapse:collapse;width:100%;font-size:14px}}
td,th{{border:1px solid #e3e7ee;padding:6px 8px;text-align:left}} th{{background:#f5f7fa}}
blockquote{{margin:10px 0;padding:8px 12px;border-left:3px solid #2457c5;background:#f5f7fa}}
cite{{display:block;font-size:12px;color:#5b6675;margin-top:4px}} .verdict{{font-size:18px;font-weight:600}}
</style></head><body>
<h1>Paper2Product verification report</h1>
<div class="muted">{esc(report['paper']['title'])} &middot; run {esc(report['run']['run_id'])} &middot;
{esc(report['run']['mode'])} run finished {esc(str(report['run']['finished_at']))}</div>
<h2>Verdict</h2>
<p class="verdict">{esc(STATUS_TEXT.get(comparison['status'], comparison['status']))} &middot;
score {score if score is not None else 'n/a'}/100 &middot; confidence {esc(comparison['confidence'])}</p>
<p>{esc(comparison.get('rationale', ''))}</p>
<h2>Measured result</h2>
<p>Test accuracy {_pct(measured.get('test_accuracy_percent'))} on {measured.get('test_samples')} examples;
test error {_pct(measured.get('test_error_percent'))} ({esc(str(measured.get('conversion')))}).</p>
<h2>Claims compared</h2>
<table><tr><th>Claim</th><th>Paper error</th><th>Paper accuracy</th><th>Our error</th><th>Gap (pp)</th><th>Status</th><th>Score</th></tr>{rows}</table>
{quotes}
<h2>Verification</h2>{verification}
<p class="muted">Every number is read from the run's metrics.json or parsed from a quoted sentence of the PDF.
Extraction: {esc(report['extraction']['method'])} ({esc(report['extraction']['confidence_level'])} confidence).</p>
</body></html>"""
