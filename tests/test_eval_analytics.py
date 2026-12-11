"""Tests for evaluation analytics utilities."""

import json
from pathlib import Path

import pandas as pd
import pytest

from aurora.eval.analytics import (
    _failure_taxonomy,
    _latency_series,
    diff_sbom,
    export_metrics_csv,
    generate_dashboard,
    load_metrics,
)


def _write_metric(path: Path, suite: str) -> None:
    path.write_text(json.dumps({"suite": suite, "success_rate": 0.7}), encoding="utf-8")


def test_load_metrics(tmp_path: Path):
    metrics_file = tmp_path / "lite_metrics.json"
    _write_metric(metrics_file, "lite")
    df = load_metrics(tmp_path)
    assert not df.empty
    assert df.iloc[0]["suite"] == "lite"


def test_export_metrics_csv(tmp_path: Path):
    metrics_file = tmp_path / "lite_metrics.json"
    _write_metric(metrics_file, "lite")
    output_csv = tmp_path / "out" / "metrics.csv"
    export_metrics_csv(tmp_path, output_csv)
    assert output_csv.exists()


def test_export_metrics_csv_neutralizes_spreadsheet_formulas(tmp_path: Path):
    metrics_file = tmp_path / "unsafe_metrics.json"
    metrics_file.write_text(
        json.dumps({"suite": "=1+1", "success_rate": 1.0}),
        encoding="utf-8",
    )
    output_csv = tmp_path / "out" / "metrics.csv"

    export_metrics_csv(tmp_path, output_csv)

    assert "'=1+1" in output_csv.read_text(encoding="utf-8")


def test_generate_dashboard(tmp_path: Path):
    metrics_file = tmp_path / "lite_metrics.json"
    _write_metric(metrics_file, "lite")
    dashboard_path = tmp_path / "dash" / "index.html"
    generate_dashboard(tmp_path, dashboard_path)
    assert dashboard_path.exists()


def test_diff_sbom(tmp_path: Path):
    prev = tmp_path / "prev.json"
    curr = tmp_path / "curr.json"
    prev.write_text("prev", encoding="utf-8")
    curr.write_text("curr", encoding="utf-8")
    output = tmp_path / "diff.json"
    diff_sbom(prev, curr, output)
    payload = json.loads(output.read_text(encoding="utf-8"))
    assert payload["previous"] == "prev"
    assert payload["current"] == "curr"


def test_mixed_legacy_and_damaged_metrics_still_generate_dashboard(tmp_path: Path):
    (tmp_path / "broken_metrics.json").write_bytes(b'{"suite":')
    (tmp_path / "shape_metrics.json").write_bytes(b"[]")
    (tmp_path / "legacy_metrics.json").write_text(
        json.dumps({"exit_code": 0, "latency": "unknown", "latency_seconds": 0.5}), encoding="utf-8"
    )
    (tmp_path / "modern_metrics.json").write_text(
        json.dumps(
            {"run_id": "modern", "exit_code": 7, "duration_seconds": 2, "failure_reason": "failed"}
        ),
        encoding="utf-8",
    )
    (tmp_path / "noexit_metrics.json").write_bytes(b'{"latency_seconds": 1}')
    (tmp_path / "lite_autopilot_metrics.json").write_bytes(
        b'{"run_id":"dry-run","success_rate":1,"exit_code":0}'
    )

    frame = load_metrics(tmp_path).set_index("run_id")
    assert list(frame.index) == ["legacy", "modern", "noexit"]
    assert frame["success_rate"].dropna().to_dict() == {"legacy": 1.0, "modern": 0.0}
    assert frame["reported_success_rate"].isna().all()
    assert _latency_series(frame).to_dict() == {"legacy": 0.5, "modern": 2.0, "noexit": 1.0}
    assert _failure_taxonomy(frame).to_dict() == {"failed": 1}
    dashboard = tmp_path / "dashboard.html"
    generate_dashboard(tmp_path, dashboard)
    assert "Evaluation Trend" in dashboard.read_text(encoding="utf-8")


def test_only_complete_reported_rates_enter_measurement_export(tmp_path: Path) -> None:
    fixtures = {
        "reported": (0.75, "reported", 0, "passed", 0),
        "exit_only": (1.0, "runner_exit", 0, "passed", 0),
        "partial": (0.9, "partial_report", 7, "failed", 0),
        "contradictory": (1.0, "reported", 7, "failed", 0),
        "reported_truncation": (0.6, "reported", 0, "passed", 1),
    }
    for label, (rate, source, code, outcome, omitted) in fixtures.items():
        (tmp_path / f"{label}_metrics.json").write_text(
            json.dumps(
                {
                    "success_rate": rate,
                    "success_rate_source": source,
                    "outcome": outcome,
                    "exit_code": code,
                    "stdout_omitted_bytes": omitted,
                }
            ),
            encoding="utf-8",
        )
    export = tmp_path / "metrics.csv"
    export_metrics_csv(tmp_path, export)
    frame = pd.read_csv(export).set_index("run_id")
    assert frame["reported_success_rate"].dropna().to_dict() == {"reported": 0.75}
    assert frame.loc["exit_only", "success_rate"] == 1.0
    assert frame.loc["partial", "success_rate_source"] == "partial_report"


def test_partial_csv_failure_preserves_existing_export(tmp_path: Path, monkeypatch):
    _write_metric(tmp_path / "lite_metrics.json", "lite")
    export = tmp_path / "metrics.csv"
    export.write_bytes(b"last good CSV")

    def fail_after_writing(_df, stream, **_options):
        stream.write(b"partial")
        raise OSError("simulated interruption")

    monkeypatch.setattr(pd.DataFrame, "to_csv", fail_after_writing)
    with pytest.raises(OSError, match="simulated interruption"):
        export_metrics_csv(tmp_path, export)
    assert export.read_bytes() == b"last good CSV"
    assert {path.name for path in tmp_path.iterdir()} == {
        "lite_metrics.json",
        "metrics.csv",
        "metrics.csv.lock.sqlite3",
    }


def test_offline_dashboard_distinguishes_unreported_and_zero(tmp_path: Path):
    common = {
        "suite": "suite <A>",
        "run_id": "duplicate",
        "exit_code": 0,
        "success_rate": 0,
        "outcome": "passed",
        "latency_seconds": 0,
    }
    for name, source in [("a", "reported"), ("b", "runner_exit")]:
        (tmp_path / f"{name}_metrics.json").write_text(
            json.dumps(common | {"success_rate_source": source}), encoding="utf-8"
        )
    (tmp_path / "c_metrics.json").write_text(
        json.dumps({"failure_reason": "</td><b>reason</b>", "exit_code": 1, "latency": -1}),
        encoding="utf-8",
    )
    output = tmp_path / "trend.html"
    generate_dashboard(tmp_path, output)
    page = output.read_text(encoding="utf-8")
    assert page.startswith("<!doctype html>")
    assert "<script src=" not in page
    rows = page.split("<tbody>")[1].split("</tbody>")[0]
    assert rows.count("<td>duplicate</td>") == 2
    assert 'data-rate="0.0" data-delay="0.0"' in rows
    assert 'data-rate="" data-delay="0.0"' in rows
    assert 'data-status="Failed" data-rate="" data-delay=""' in rows
    assert "<td>suite &lt;A&gt;</td>" in rows
    assert "&lt;/td&gt;&lt;b&gt;reason&lt;/b&gt;" in rows
    assert "<b>reason</b>" not in rows


def test_small_report_stays_self_contained_and_exposes_keyboard_inspection(tmp_path: Path):
    for run in range(32):
        payload = {
            "run_id": f"sample-{run:02d}",
            "suite": "Core",
            "exit_code": 0,
            "outcome": "passed",
            "success_rate_source": "reported",
            "success_rate": run / 32,
            "latency_seconds": run / 3,
        }
        (tmp_path / f"{run}_metrics.json").write_text(json.dumps(payload), encoding="utf-8")
    report = tmp_path / "report.html"
    generate_dashboard(tmp_path, report)
    page = report.read_text(encoding="utf-8")
    # Catch accidental bundling of a chart runtime into every report.
    assert report.stat().st_size < 64 * 1024
    assert '<svg id="chart"' in page
    assert 'type="range"' in page and 'aria-label="Inspect run"' in page
    assert '<script src=' not in page
    assert page.count('<tr tabindex="-1"') == 32
