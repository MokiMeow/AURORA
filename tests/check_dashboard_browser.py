"""Optional offline browser regression check. See docs/cli/evaluation.md."""

from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path
from xml.etree import ElementTree

from playwright.sync_api import Page, sync_playwright

from aurora.eval.analytics import generate_dashboard


def build_report(folder: Path) -> str:
    common = {
        "suite": "Core",
        "run_id": "duplicate",
        "exit_code": 0,
        "outcome": "passed",
        "success_rate_source": "reported",
    }
    for i, fields in enumerate(
        [
            {"success_rate": 0, "latency_seconds": 0},
            {"success_rate": 1, "latency_seconds": 1, "success_rate_source": "runner_exit"},
            {"success_rate": 0.5, "latency_seconds": 2},
            {"run_id": "stopped", "exit_code": 1, "failure_reason": "Interrupted"},
            {"run_id": "other", "suite": "Extended", "success_rate": 0.7},
        ]
    ):
        (folder / f"{i}_metrics.json").write_text(json.dumps(common | fields), encoding="utf-8")
    report = folder / "dashboard.html"
    generate_dashboard(folder, report)
    return report.read_text(encoding="utf-8")


def exercise(page: Page, html: str) -> None:
    page.set_default_timeout(5000)
    page.set_content(html)
    assert page.evaluate("document.body.scrollWidth <= window.innerWidth")
    assert page.inner_text("#rates") == "3"
    assert page.inner_text("#median") == "1 s"
    # Mixed suites have just a point series. Within one suite, a missing
    # rate splits the line into two separate SVG subpaths.
    series = page.locator('#chart path[stroke="#007565"]')
    assert series.count() == 1
    page.select_option("#suite", label="Core")
    assert series.count() == 2
    assert (series.first.get_attribute("d") or "").count("M") == 2

    page.press("#position", "Home")
    assert "0.00%" in page.inner_text("#reading") and "0 s" in page.inner_text("#reading")
    page.click("#pin")
    assert "Move the slider" in page.inner_text("#message")
    assert page.locator("tr[data-pinned]").evaluate("row => row.sectionRowIndex") == 0
    page.press("#position", "ArrowRight")
    assert "No rate" in page.inner_text("#reading")
    assert page.inner_text("#score-change strong") == "Unavailable"
    assert page.inner_text("#time-change strong") == "+1 s"
    page.press("#position", "ArrowRight")
    assert page.inner_text("#score-change strong") == "+50 points"
    assert page.inner_text("#time-change strong") == "+2 s"
    assert page.evaluate("document.body.scrollWidth <= window.innerWidth")
    page.click("#pin")
    assert not page.is_visible("#comparison")
    assert page.locator("#baseline").count() == 0
    page.click("#pin")
    page.press("#position", "Home")
    assert page.inner_text("#score-change strong") == "−50 points"
    assert page.inner_text("#time-change strong") == "−2 s"
    page.select_option("#suite", label="Extended")
    assert "outside filters" in page.inner_text("#reference-label")
    assert "same named suite" in page.inner_text("#message")
    assert not page.is_visible("#score-change") and not page.is_visible("#time-change")
    page.select_option("#suite", label="Core")
    assert page.inner_text("#reference-label") == "Baseline · #3"
    page.press("#position", "Home")
    page.press("#position", "ArrowRight")
    page.press("#position", "Enter")
    assert page.locator("tr:focus").evaluate("row => row.sectionRowIndex") == 1

    page.select_option("#subset", "failed")
    assert not page.is_visible("#plot") and not page.is_visible("#save")
    assert "No reported rates" in page.inner_text("#hint")
    page.fill("#query", "no matching run")
    assert page.is_visible("#empty")
    page.click('button[type="reset"]')
    page.wait_for_function("document.getElementById('count').textContent === '5 / 5'")
    assert not page.is_visible("#comparison")
    assert page.locator("tr[data-pinned]").count() == 0
    page.select_option("#subset", "reported")
    page.press("#position", "Home")
    page.click("#pin")
    page.press("#position", "ArrowRight")
    assert page.locator("#baseline").count() == 1
    with page.expect_download() as download:
        page.click("#save")
    chart = download.value.path()
    assert chart is not None
    root = ElementTree.parse(chart).getroot()
    assert root.tag == "{http://www.w3.org/2000/svg}svg"
    labels = "".join(root.itertext())
    assert "Run history (3)" in labels and "duplicate" not in labels
    assert root.find(".//*[@id='cursor']") is None
    assert root.find(".//*[@id='baseline']") is None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium", help="Use a local Chromium executable")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        html = build_report(Path(tmp))
        browser = pw.chromium.launch(executable_path=args.chromium)
        try:
            for width in (320, 390, 768, 1140):
                page = browser.new_page(viewport={"width": width, "height": 900}, offline=True)
                errors: list[object] = []
                page.on("request", lambda request: errors.append(request.url))
                page.on("pageerror", lambda error: errors.append(str(error)))
                exercise(page, html)
                assert not errors, errors
                page.close()
            plain = browser.new_page(java_script_enabled=False, offline=True)
            plain.set_content(html)
            assert plain.locator("tbody tr:visible").count() == 5
        finally:
            browser.close()
    print("Offline dashboard checks passed at four widths and with scripting disabled.")


if __name__ == "__main__":
    main()
