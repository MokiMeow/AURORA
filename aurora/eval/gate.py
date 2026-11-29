"""Pair fully graded SWE-bench runs and check their regression budget."""

import hashlib
import json
import re
from math import log10
from pathlib import Path

from aurora.files import file_sha256

PIN_DIGEST_FIELDS = {"report_sha256", "dataset_sha256", "grader_sha256"}


def _distinct_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    fields: dict[str, object] = {}
    for key, value in pairs:
        if key in fields:
            raise ValueError(f"Duplicate report field {key!a}")
        fields[key] = value
    return fields


def _instance_ids(values: object, name: str) -> set[str]:
    if not isinstance(values, list) or any(
        not isinstance(value, str) or not value.strip() for value in values
    ):
        raise ValueError(f"Expected {name} to be a list of nonempty instance IDs")
    ids = set(values)
    if len(ids) != len(values):
        raise ValueError(f"Duplicate instance IDs in {name}")
    return ids


def _check_report_coverage(report: dict, graded: set[str]) -> None:
    for outcome in ("completed", "submitted"):
        ids_name, count_name = f"{outcome}_ids", f"{outcome}_instances"
        ids = _instance_ids(report[ids_name], ids_name) if ids_name in report else None
        if ids is not None and not graded <= ids:
            raise ValueError(f"{ids_name} does not cover the graded instances")
        if ids is not None and outcome == "completed" and ids != graded:
            raise ValueError("completed_ids contains instances outside the graded dataset")
        if count_name in report:
            count = report[count_name]
            if type(count) is not int or count < len(graded):
                raise ValueError(f"{count_name} does not cover the graded instances")
            if outcome == "completed" and count != len(graded):
                raise ValueError("completed_instances does not match the graded dataset")
            if ids is not None and count != len(ids):
                raise ValueError(f"Declared count {count_name} does not match {ids_name}")


def _graded_cases(data: bytes) -> tuple[set[str], set[str]]:
    report = json.loads(data.decode("utf-8"), object_pairs_hook=_distinct_fields)
    if not isinstance(report, dict):
        raise TypeError("Expected a SWE-bench run summary object")
    groups: dict[str, set[str]] = {}
    for name in (
        "resolved_ids",
        "unresolved_ids",
        "incomplete_ids",
        "empty_patch_ids",
        "error_ids",
        "infra_failure_ids",
        "ambiguous_failure_ids",
    ):
        values = (
            report.get(name) if name in {"resolved_ids", "unresolved_ids"} else report.get(name, [])
        )
        groups[name] = _instance_ids(values, name)
        count_name = name.removesuffix("_ids") + "_instances"
        if count_name in report:
            count = report[count_name]
            if type(count) is not int or count != len(groups[name]):
                raise ValueError(f"Declared count {count_name} does not match {name}")
    resolved, unresolved = groups["resolved_ids"], groups["unresolved_ids"]
    if resolved & unresolved:
        raise ValueError("Instance IDs cannot be both resolved and unresolved")
    ungraded = groups["incomplete_ids"] | groups["empty_patch_ids"] | groups["error_ids"]
    if ungraded:
        raise ValueError(f"Report contains {len(ungraded)} ungraded instances")
    uncertain = groups["infra_failure_ids"] | groups["ambiguous_failure_ids"]
    if uncertain:
        raise ValueError(f"Report contains {len(uncertain)} infrastructure or ambiguous failures")
    reasons = report.get("failure_reasons", {})
    if not isinstance(reasons, dict):
        raise TypeError("Expected failure_reasons to be an object")
    if reasons:
        raise ValueError("Report contains infrastructure or ambiguous failure reasons")
    graded = resolved | unresolved
    total = report.get("total_instances")
    if type(total) is not int or total <= 0 or len(graded) != total:
        raise ValueError("Graded instances must cover the nonempty declared dataset")
    _check_report_coverage(report, graded)
    return resolved, unresolved


def _exact_p_value(improvements: int, regressions: int) -> tuple[float, float]:
    discordant = improvements + regressions
    if discordant == 0 or abs(improvements - regressions) <= 1:
        return 1.0, 0.0
    # Sum the smaller tail of Binomial(discordant, 0.5) using exact integer counts.
    term = tail = 1
    for i in range(1, min(improvements, regressions) + 1):
        term = term * (discordant - i + 1) // i
        tail += term
    numerator = 2 * tail
    probability = min(1.0, numerator / (1 << discordant))
    log_probability = min(0.0, log10(numerator) - discordant * log10(2))
    return probability, log_probability


def build_evaluation_pin(report: Path, dataset: Path, grader: Path) -> dict:
    """Bind a run summary to operator-selected immutable benchmark inputs."""
    return {
        "version": 1,
        "report_sha256": file_sha256(report),
        "dataset_sha256": file_sha256(dataset),
        "grader_sha256": file_sha256(grader),
    }


def _verify_pin(path: Path, summary: bytes) -> dict:
    pin = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_distinct_fields)
    if not isinstance(pin, dict) or pin.keys() != PIN_DIGEST_FIELDS | {"version"}:
        raise ValueError("Expected a versioned evaluation pin object")
    if type(pin["version"]) is not int or pin["version"] != 1:
        raise ValueError("Unsupported evaluation pin version")
    if any(
        not isinstance(pin[field], str) or not re.fullmatch(r"[0-9a-f]{64}", pin[field])
        for field in PIN_DIGEST_FIELDS
    ):
        raise ValueError("Invalid SHA-256 field in evaluation pin")
    if pin["report_sha256"] != hashlib.sha256(summary).hexdigest():
        raise ValueError("Pinned SHA-256 does not match the run summary bytes")
    return pin


def _read_run(
    path: Path, pin_path: Path | None, label: str
) -> tuple[set[str], set[str], dict | None]:
    try:
        summary = path.read_bytes()
        pin = _verify_pin(pin_path, summary) if pin_path is not None else None
        resolved, unresolved = _graded_cases(summary)
    except (OSError, ValueError, TypeError, RecursionError) as exc:
        raise ValueError(f"{label} report: {exc}") from exc
    return resolved, unresolved, pin


def compare_swebench_runs(
    baseline: Path,
    candidate: Path,
    max_regressions: int,
    *,
    baseline_pin: Path | None = None,
    candidate_pin: Path | None = None,
    require_pins: bool = False,
) -> dict:
    """Return a deterministic verdict and case-ID changes for the same graded cohort."""
    if max_regressions < 0:
        raise ValueError("The regression budget must be nonnegative")
    if (baseline_pin is None) != (candidate_pin is None) or (require_pins and baseline_pin is None):
        raise ValueError("Both baseline and candidate pins are required")
    base_pass, base_fail, base_pin = _read_run(baseline, baseline_pin, "Baseline")
    new_pass, new_fail, new_pin = _read_run(candidate, candidate_pin, "Candidate")

    base_ids, new_ids = base_pass | base_fail, new_pass | new_fail
    if base_ids != new_ids:
        return {
            "status": "invalid",
            "reason": "Compared cohorts differ",
            "baseline_only_ids": sorted(base_ids - new_ids),
            "candidate_only_ids": sorted(new_ids - base_ids),
        }

    improved = sorted(base_fail & new_pass)
    regressed = sorted(base_pass & new_fail)
    comparability = {"mode": "legacy_unpinned"}
    if base_pin is not None and new_pin is not None:
        for field, label in (
            ("dataset_sha256", "dataset snapshot"),
            ("grader_sha256", "grader file"),
        ):
            if base_pin[field] != new_pin[field]:
                raise ValueError(f"Pinned {label} differs between baseline and candidate")
            comparability[field] = base_pin[field]
        comparability["mode"] = "matching_pins"
    p_value, log_p_value = _exact_p_value(len(improved), len(regressed))
    return {
        "status": "pass" if len(regressed) <= max_regressions else "fail",
        "case_count": len(base_ids),
        "baseline_resolved": len(base_pass),
        "candidate_resolved": len(new_pass),
        "both_resolved": len(base_pass & new_pass),
        "both_unresolved": len(base_fail & new_fail),
        "improved_ids": improved,
        "regressed_ids": regressed,
        "max_regressions": max_regressions,
        "mcnemar_exact_p_value": p_value,
        "mcnemar_log10_p_value": log_p_value,
        "comparability": comparability,
    }
