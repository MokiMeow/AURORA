"""Pair fully graded SWE-bench runs and check their regression budget."""

import json
from pathlib import Path


def _distinct_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    fields: dict[str, object] = {}
    for key, value in pairs:
        if key in fields:
            raise ValueError(f"Duplicate report field {key!a}")
        fields[key] = value
    return fields


def _graded_cases(path: Path) -> tuple[set[str], set[str]]:
    report = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_distinct_fields)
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
        if not isinstance(values, list) or any(
            not isinstance(value, str) or not value.strip() for value in values
        ):
            raise ValueError(f"Expected {name} to be a list of nonempty instance IDs")
        groups[name] = set(values)
        if len(groups[name]) != len(values):
            raise ValueError(f"Duplicate instance IDs in {name}")
        count_name = name.removesuffix("_ids") + "_instances"
        if count_name in report:
            count = report[count_name]
            if type(count) is not int or count != len(values):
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
    total = report.get("total_instances")
    if type(total) is not int or total <= 0 or len(resolved | unresolved) != total:
        raise ValueError("Graded instances must cover the nonempty declared dataset")
    return resolved, unresolved


def _exact_p_value(improvements: int, regressions: int) -> float:
    discordant = improvements + regressions
    if discordant == 0 or abs(improvements - regressions) <= 1:
        return 1.0
    # Sum the smaller tail of Binomial(discordant, 0.5) using exact integer counts.
    term = tail = 1
    for i in range(1, min(improvements, regressions) + 1):
        term = term * (discordant - i + 1) // i
        tail += term
    return min(1.0, (2 * tail) / (1 << discordant))


def compare_swebench_runs(baseline: Path, candidate: Path, max_regressions: int) -> dict:
    """Return a deterministic verdict and case-ID changes for the same graded cohort."""
    if max_regressions < 0:
        raise ValueError("The regression budget must be nonnegative")
    try:
        base_pass, base_fail = _graded_cases(baseline)
    except (OSError, ValueError, TypeError, RecursionError) as exc:
        raise ValueError(f"Baseline report: {exc}") from exc
    try:
        new_pass, new_fail = _graded_cases(candidate)
    except (OSError, ValueError, TypeError, RecursionError) as exc:
        raise ValueError(f"Candidate report: {exc}") from exc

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
        "mcnemar_exact_p_value": _exact_p_value(len(improved), len(regressed)),
    }
