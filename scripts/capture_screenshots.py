"""Drive the UI end to end in a real browser and save one PNG per step.

Requires the dev extra `playwright` and a local Chrome/Edge (no browser download):
    pip install -r requirements-dev.txt
    python scripts/capture_screenshots.py --base http://127.0.0.1:8000 --pdf backend/data/papers/lecun98.pdf \
        --out docs/endsem/screenshots --run-mode full

With --existing-run the script does not start training: it opens the stored run
through "Load last real run" and captures the same steps from SQLite.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from playwright.sync_api import Page, sync_playwright


def shot(page: Page, out: Path, name: str, full: bool = True) -> None:
    """Save a screenshot and print its path."""
    path = out / f"{name}.png"
    page.evaluate("document.getElementById('toast').hidden = true")
    page.screenshot(path=str(path), full_page=full)
    print(f"saved {path}", flush=True)


def main() -> int:
    """Run the capture flow; returns non-zero if the page logged errors."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base", default="http://127.0.0.1:8000")
    parser.add_argument("--pdf", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--run-mode", choices=("full", "quick"), default="quick")
    parser.add_argument("--extract-mode", choices=("auto", "rule_based"), default="auto")
    parser.add_argument("--existing-run", action="store_true")
    parser.add_argument("--channel", default="msedge", help="installed browser channel: msedge or chrome")
    parser.add_argument("--width", type=int, default=1360)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    errors: list[str] = []

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=args.channel, headless=True)
        page = browser.new_page(viewport={"width": args.width, "height": 900}, device_scale_factor=1.5)
        page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.goto(args.base + "/")
        page.wait_for_selector("#health-pill:not(:has-text('Connecting'))")

        if args.existing_run:
            page.click("#load-last-run")
            page.wait_for_selector("#report-view .score-big", timeout=60_000)
            page.wait_for_selector("#past-runs table")
            for step, name in ((1, "01-upload"), (2, "02-claims"), (3, "03-plan"), (4, "04-run")):
                page.click(f"[data-goto='{step}']")
                page.wait_for_timeout(900)
                shot(page, args.out, name)
            page.click("[data-goto='5']")
            page.wait_for_selector("#past-runs table")
            page.wait_for_timeout(600)
            shot(page, args.out, "05-report-card")
        else:
            if args.pdf is None:
                parser.error("--pdf is required unless --existing-run is used")
            shot(page, args.out, "00-start", full=False)
            page.set_input_files("#file-input", str(args.pdf))
            page.wait_for_selector("#paper-view .paper-title", timeout=120_000)
            shot(page, args.out, "01-upload")
            page.click("#to-extract")
            page.check(f"input[name='extract-mode'][value='{args.extract_mode}']")
            page.click("#extract-btn")
            page.wait_for_selector("#claims-view table", timeout=300_000)
            shot(page, args.out, "02-claims")
            page.click("#to-plan")
            page.click("#plan-btn")
            page.wait_for_selector("#plan-view .card-head", timeout=60_000)
            shot(page, args.out, "03-plan")
            page.click("#to-run")
            page.check(f"input[name='run-mode'][value='{args.run_mode}']")
            page.click("#run-btn")
            page.wait_for_selector("#run-status .badge", timeout=60_000)
            page.wait_for_function(
                "() => document.querySelectorAll('#epoch-table tbody tr').length >= 1", timeout=3_600_000
            )
            shot(page, args.out, "04a-run-in-progress")
            page.wait_for_selector("#to-verify-bar:not([hidden])", timeout=3_600_000)
            page.wait_for_timeout(800)
            shot(page, args.out, "04-run")
            page.click("#to-verify")
            page.wait_for_selector("#report-view .score-big", timeout=60_000)
            page.wait_for_selector("#past-runs table")
            page.wait_for_timeout(600)
            shot(page, args.out, "05-report-card")
        print(f"final_url={page.url}", flush=True)
        browser.close()

    if errors:
        print("browser errors:", *errors, sep="\n  ", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
