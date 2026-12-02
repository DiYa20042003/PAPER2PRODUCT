"""M9: run the full pipeline on a PDF through the live API and save the evidence.

    python backend/scripts/run_m9_e2e.py --api http://127.0.0.1:8000 \
        --pdf backend/data/papers/lecun98.pdf --extract-mode rule_based --out docs/endsem/m9

Steps: POST /papers -> POST /papers/{id}/analyze -> POST /papers/{id}/plan ->
POST /papers/{id}/run (full) -> poll GET /runs/{id} -> GET /papers/{id}/report.
Writes report.json, report.md, run.json and plan.json to --out. Only the
standard library is used so it runs from any Python environment.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


def call(
    base: str,
    path: str,
    *,
    method: str = "GET",
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
    raw: bool = False,
) -> Any:
    """Send one request and return parsed JSON (or text with ``raw``)."""
    request = Request(f"{base}{path}", data=body, headers=headers or {}, method=method)
    try:
        with urlopen(request, timeout=600) as response:
            text = response.read().decode("utf-8")
    except HTTPError as error:
        raise SystemExit(f"{method} {path} -> HTTP {error.code}: {error.read().decode('utf-8', 'replace')}") from None
    except URLError as error:
        raise SystemExit(f"{method} {path} failed: {error.reason}. Is the server running?") from None
    return text if raw else json.loads(text)


def post_json(base: str, path: str, payload: dict[str, Any]) -> Any:
    """POST a JSON body."""
    return call(
        base, path, method="POST", body=json.dumps(payload).encode(), headers={"Content-Type": "application/json"}
    )


def upload(base: str, pdf: Path) -> dict[str, Any]:
    """POST a PDF as multipart/form-data."""
    boundary = uuid.uuid4().hex
    body = (
        (
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{pdf.name}"\r\n'
            "Content-Type: application/pdf\r\n\r\n"
        ).encode()
        + pdf.read_bytes()
        + f"\r\n--{boundary}--\r\n".encode()
    )
    return call(
        base, "/papers", method="POST", body=body, headers={"Content-Type": f"multipart/form-data; boundary={boundary}"}
    )


def main() -> int:
    """Run the pipeline and save its outputs."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--api", default="http://127.0.0.1:8000")
    parser.add_argument("--pdf", type=Path, default=Path("backend/data/papers/lecun98.pdf"))
    parser.add_argument("--extract-mode", choices=("auto", "rule_based"), default="auto")
    parser.add_argument("--run-mode", choices=("full", "quick"), default="full")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    base = args.api.rstrip("/")

    health = call(base, "/health")
    print(f"health llm_configured={health['llm_configured']}", flush=True)
    paper = upload(base, args.pdf)
    print(f"paper_id={paper['paper_id']} pages={paper['page_count']} sections={len(paper['sections'])}", flush=True)
    analysis = post_json(base, f"/papers/{paper['paper_id']}/analyze", {"mode": args.extract_mode})
    print(
        f"extraction={analysis['extraction_method']} model={analysis['model']} "
        f"claims={len(analysis['claims'])} dropped={analysis['unsupported_count']}",
        flush=True,
    )
    plan = post_json(base, f"/papers/{paper['paper_id']}/plan", {})
    print(
        f"plan_id={plan['plan_id']} status={plan['status']} "
        f"references={[(c['key'], c['error_percent']) for c in plan['reference_claims']]} "
        f"differences={[d['dimension'] for d in plan['differences']]}",
        flush=True,
    )
    if plan["status"] != "READY":
        print(f"blocked: {plan['blockers']}", flush=True)
        return 2
    started = post_json(base, f"/papers/{paper['paper_id']}/run", {"mode": args.run_mode})
    run_id = started["run_id"]
    print(f"run_id={run_id} mode={started['mode']}", flush=True)

    cursor = 0
    while True:
        run = call(base, f"/runs/{run_id}?after_log_id={cursor}")
        for line in run["logs"]:
            if "progress" not in line["message"]:
                print(f"  {line['message']}", flush=True)
        cursor = run["next_log_id"]
        if run["status"] in ("done", "failed"):
            break
        time.sleep(3)
    full_run = call(base, f"/runs/{run_id}")
    if run["status"] != "done":
        print(f"run failed: {run['error']}", flush=True)
        return 1

    report = call(base, f"/papers/{paper['paper_id']}/report?run_id={run_id}")
    markdown = call(base, f"/papers/{paper['paper_id']}/report.md?run_id={run_id}", raw=True)
    for name, payload in (
        ("report.json", report),
        ("run.json", full_run),
        ("plan.json", plan),
        (
            "analysis_summary.json",
            {k: v for k, v in analysis.items() if k != "claims"} | {"claims": len(analysis["claims"])},
        ),
    ):
        (args.out / name).write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (args.out / "report.md").write_text(markdown, encoding="utf-8")
    comparison = report["comparison"]
    print(
        f"verdict={comparison['status']} score={comparison['score']} confidence={comparison['confidence']}", flush=True
    )
    for claim in comparison["claims"]:
        print(
            f"  {claim['label']}: paper {claim['reference']['error_percent']}% vs ours "
            f"{comparison['measured']['test_error_percent']}% -> gap {claim['gap_pp']} pp, "
            f"{claim['status']}, score {claim['score']}",
            flush=True,
        )
    print(f"saved to {args.out}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
