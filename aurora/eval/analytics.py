"""Analytics utilities for evaluation results."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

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


def _failure_taxonomy(df: pd.DataFrame) -> pd.Series:
    exit_codes = _numeric_column(df, "exit_code")
    failed = exit_codes.notna() & exit_codes.ne(0)
    if "failure_reason" in df.columns:
        failed |= exit_codes.isna() & df["failure_reason"].notna()
        reasons = df.loc[failed, "failure_reason"].map(
            lambda value: value if isinstance(value, str) and value else "unknown"
        )
        return reasons.value_counts()
    failures = df[failed]
    return failures.groupby("suite").size()


def _latency_series(df: pd.DataFrame) -> pd.Series:
    return (
        _numeric_column(df, "latency")
        .fillna(_numeric_column(df, "latency_seconds"))
        .fillna(_numeric_column(df, "duration_seconds"))
    )


def generate_dashboard(results_dir: Path, dashboard_html: Path) -> None:
    with artifact_lock(dashboard_html) as destination:
        _generate_dashboard(results_dir, destination)


def _generate_dashboard(results_dir: Path, dashboard_html: Path) -> None:
    df = load_metrics(results_dir)
    if df.empty:
        write_atomic(dashboard_html, b"<p>No evaluation runs yet.</p>")
        return

    fig = make_subplots(
        rows=2,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.1,
        subplot_titles=("Reported Success Rate", "Latency (seconds)"),
    )
    fig.add_trace(
        go.Scatter(
            x=df["run_id"],
            y=df["reported_success_rate"],
            mode="lines+markers",
            name="Reported Success Rate",
            line=dict(color="#2ca02c"),
        ),
        row=1,
        col=1,
    )
    if not df["reported_success_rate"].notna().any():
        fig.add_annotation(
            text="No benchmark success rates were reported.",
            x=0.5, y=0.5, xref="x domain", yref="y domain", showarrow=False,
        )
    latency_series = _latency_series(df)
    if latency_series.notna().any():
        fig.add_trace(
            go.Bar(
                x=df["run_id"],
                y=latency_series,
                name="Latency (s)",
                marker_color="#1f77b4",
            ),
            row=2,
            col=1,
        )
    fig.update_layout(
        title="Evaluation Trend",
        height=600,
        showlegend=True,
        margin=dict(l=40, r=40, t=60, b=40),
    )

    failures = _failure_taxonomy(df)
    if not failures.empty:
        heatmap = go.Figure(
            data=[
                go.Heatmap(
                    z=[failures.values.tolist()],
                    x=failures.index.tolist(),
                    y=["failures"],
                    colorscale="Reds",
                    showscale=True,
                    name="Failure taxonomy",
                )
            ]
        )
        heatmap.update_layout(height=300, margin=dict(l=40, r=40, t=40, b=40))
        figs = [fig, heatmap]
    else:
        figs = [fig]

    html_parts = [f.to_html(full_html=False, include_plotlyjs="cdn") for f in figs]
    write_atomic(dashboard_html, "\n".join(html_parts).encode("utf-8"))


def diff_sbom(prev: Path | None, current: Path, output_path: Path) -> None:
    payload = {
        "previous": prev.read_text(encoding="utf-8") if prev and prev.exists() else None,
        "current": current.read_text(encoding="utf-8") if current.exists() else None,
    }
    write_atomic(output_path, json.dumps(payload, indent=2).encode("utf-8"))
