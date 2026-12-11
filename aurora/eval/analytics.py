"""Analytics utilities for evaluation results."""

from __future__ import annotations

import json
import logging
from html import escape
from pathlib import Path

import pandas as pd
from plotly.offline import get_plotlyjs

from aurora.files import artifact_lock, atomic_output, write_atomic

from .measurements import reported_success_rate

LOGGER = logging.getLogger(__name__)


def _safe_csv_cell(value: object) -> object:
    """Keep spreadsheet programs from interpreting untrusted text as formulas."""

    if isinstance(value, str) and value.startswith(("=", "+", "-", "@")):
        return f"'{value}"
    return value


def load_metrics(results_dir: Path) -> pd.DataFrame:
    records = []
    for path in sorted(results_dir.glob("*_metrics.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, RecursionError):
            LOGGER.warning("Skipping unreadable evaluation metrics file %s", path.name)
            continue
        if not isinstance(payload, dict) or not payload:
            LOGGER.warning("Skipping invalid evaluation metrics file %s", path.name)
            continue
        if path.name.endswith("_autopilot_metrics.json") and payload.get("run_id") == "dry-run":
            continue
        if not isinstance(payload.get("run_id"), str):
            payload["run_id"] = path.stem.removesuffix("_metrics")
        if not isinstance(payload.get("suite"), str):
            payload["suite"] = "unknown"
        payload["reported_success_rate"] = reported_success_rate(payload)
        payload.setdefault("success_rate_source", "legacy_unclassified")
        records.append(payload)
    if not records:
        return pd.DataFrame()
    df = pd.DataFrame(records)
    success = _numeric_column(df, "success_rate")
    exit_codes = _numeric_column(df, "exit_code")
    success_by_exit = exit_codes.eq(0).astype(float).where(exit_codes.notna())
    df["success_rate"] = success.fillna(success_by_exit)
    return df.sort_values("run_id", kind="stable")


def _numeric_column(df: pd.DataFrame, name: str) -> pd.Series:
    values = pd.to_numeric(df.get(name, pd.Series(index=df.index, dtype=float)), errors="coerce")
    return values.replace([float("inf"), float("-inf")], float("nan"))


def export_metrics_csv(results_dir: Path, output_csv: Path) -> None:
    with artifact_lock(output_csv) as destination:
        _export_metrics_csv(results_dir, destination)


def _export_metrics_csv(results_dir: Path, output_csv: Path) -> None:
    df = load_metrics(results_dir)
    if df.empty:
        write_atomic(output_csv, b"")
        return
    safe_df = df.copy()
    for column in safe_df.select_dtypes(include=["object", "string"]).columns:
        safe_df[column] = safe_df[column].map(_safe_csv_cell)
    with atomic_output(output_csv) as output:
        safe_df.to_csv(output, index=False, encoding="utf-8")


def _failure_reasons(df: pd.DataFrame, exit_codes: pd.Series) -> pd.Series:
    """Return one label per failed run, keeping the original row indices."""
    failed = exit_codes.notna() & exit_codes.ne(0)
    if "failure_reason" in df.columns:
        failed |= exit_codes.isna() & df["failure_reason"].notna()
        reasons = df.loc[failed, "failure_reason"].map(
            lambda value: value if isinstance(value, str) and value else "unknown"
        )
        return reasons
    return df.loc[failed, "suite"]


def _failure_taxonomy(df: pd.DataFrame) -> pd.Series:
    return _failure_reasons(df, _numeric_column(df, "exit_code")).value_counts()


def _latency_series(df: pd.DataFrame) -> pd.Series:
    return (
        _numeric_column(df, "latency")
        .fillna(_numeric_column(df, "latency_seconds"))
        .fillna(_numeric_column(df, "duration_seconds"))
    )


def generate_dashboard(results_dir: Path, dashboard_html: Path) -> None:
    with artifact_lock(dashboard_html) as destination:
        _generate_dashboard(results_dir, destination)


def _dashboard_rows(df: pd.DataFrame) -> str:
    """Keep the table readable offline and without scripting.

    Untrusted metric text goes into escaped cells only. The chart reads
    numeric data attributes, so duplicate run IDs retain distinct points.
    """
    codes = _numeric_column(df, "exit_code")
    delays = _latency_series(df)
    reasons = _failure_reasons(df, codes).reindex(df.index)
    rows = []
    for run, suite, rate, delay, code, reason in zip(
        df["run_id"], df["suite"], df["reported_success_rate"], delays, codes, reasons
    ):
        if pd.notna(reason):
            status = "Failed"
        else:
            status = "Passed" if pd.notna(code) else "Unknown"
            reason = "—"
        score = float(rate) if pd.notna(rate) else None
        seconds = float(delay) if pd.notna(delay) and delay >= 0 else None
        cells = (
            run, suite, status, f"{score:.2%}" if score is not None else "—",
            f"{seconds:.4g} s" if seconds is not None else "—", reason,
        )
        rows.append(
            f'<tr tabindex="-1" data-status="{status}" '
            f'data-rate="{score if score is not None else ""}" '
            f'data-delay="{seconds if seconds is not None else ""}">'
            + "".join(f"<td>{escape(value)}</td>" for value in cells)
            + "</tr>"
        )
    return "\n".join(rows)


def _generate_dashboard(results_dir: Path, dashboard_html: Path) -> None:
    df = load_metrics(results_dir)
    if df.empty:
        write_atomic(dashboard_html, b"<p>No evaluation runs yet.</p>")
        return

    template = Path(__file__).with_name("dashboard.html").read_text(encoding="utf-8")
    # Bundle the plotting library once so opening a report needs no CDN.
    html = template.replace("/* PLOTLY */", get_plotlyjs(), 1)
    write_atomic(dashboard_html, html.replace("<!-- RUNS -->", _dashboard_rows(df), 1).encode("utf-8"))


def diff_sbom(prev: Path | None, current: Path, output_path: Path) -> None:
    payload = {
        "previous": prev.read_text(encoding="utf-8") if prev and prev.exists() else None,
        "current": current.read_text(encoding="utf-8") if current.exists() else None,
    }
    write_atomic(output_path, json.dumps(payload, indent=2).encode("utf-8"))
