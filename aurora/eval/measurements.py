"""Evaluate the evidence behind reported benchmark rates."""

from collections.abc import Mapping


def valid_success_rate(value: object) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= 1:
        return float(value)
    return None


def reported_success_rate(metrics: Mapping[str, object]) -> float | None:
    declaration_issues = metrics.get("runner_measurement_issues")
    if (
        metrics.get("success_rate_source") != "reported"
        or metrics.get("outcome") != "passed"
        or metrics.get("stdout_omitted_bytes", 0) != 0
        or (isinstance(declaration_issues, Mapping) and "success_rate" in declaration_issues)
    ):
        return None
    code = metrics.get("exit_code")
    if type(code) is not int or code != 0:
        return None
    return valid_success_rate(metrics.get("success_rate"))
