"""Utilities for comparing evaluation metric files."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Dict, List

from .measurements import reported_success_rate


def _load_metrics(path: Path) -> Dict[str, Any]:
    metrics = json.loads(path.read_text(encoding="utf-8"), parse_float=_finite, parse_constant=_finite)
    if not isinstance(metrics, dict):
        raise ValueError(f"{path.name} must contain a JSON object")
    return metrics


def _finite(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("Metrics must contain finite JSON numbers")
    return value


def compare_metrics(path_a: Path, path_b: Path, *, changes_only: bool = False) -> List[dict[str, Any]]:
    metrics_a = _load_metrics(path_a)
    metrics_b = _load_metrics(path_b)
    keys = sorted(set(metrics_a.keys()) | set(metrics_b.keys()))
    diff: List[dict[str, Any]] = []
    for key in keys:
        value_a = metrics_a.get(key)
        value_b = metrics_b.get(key)
        if changes_only and key in metrics_a and key in metrics_b and json.dumps(
            value_a, sort_keys=True
        ) == json.dumps(value_b, sort_keys=True):
            continue
        numeric_a = _as_number(value_a)
        numeric_b = _as_number(value_b)
        if key == "success_rate" and (
            "success_rate_source" in metrics_a or "success_rate_source" in metrics_b
        ):
            numeric_a = reported_success_rate(metrics_a)
            numeric_b = reported_success_rate(metrics_b)
        try:
            delta = numeric_b - numeric_a if numeric_a is not None and numeric_b is not None else None
        except OverflowError:
            delta = None
        if isinstance(delta, float) and not math.isfinite(delta):
            delta = None
        diff.append(
            {
                "metric": key,
                "run_a": value_a,
                "run_b": value_b,
                "delta": delta,
            }
        )
        if changes_only:
            diff[-1]["change"] = (
                "added" if key not in metrics_a else "removed" if key not in metrics_b else "changed"
            )
    return diff


def _as_number(value: Any) -> int | float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    try:
        return _finite(value)
    except (TypeError, ValueError, OverflowError):
        return None
