"""Compliance policy engine for governance bundles."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .sbom import is_cyclonedx


@dataclass(slots=True)
class CompliancePolicy:
    max_bias_score: float
    require_sbom: bool = True
    require_sbom_evidence: bool = False
    require_evaluation_evidence: bool = False

    def evaluate(self, report: dict[str, Any], *, embedded_sbom: object = None) -> list[str]:
        if not isinstance(report, dict) or not isinstance(report.get("metrics", {}), dict):
            return ["Invalid evaluation metrics"]
        issues: list[str] = []
        metrics = report.get("metrics", {})
        code = metrics.get("exit_code", 0)
        if self.require_evaluation_evidence and "exit_code" not in metrics:
            issues.append("Missing evaluation exit code")
        elif type(code) is not int or code != 0:
            issues.append("Evaluation did not exit successfully")
        elif (
            self.require_evaluation_evidence
            and "outcome" in metrics
            and metrics["outcome"] != "passed"
        ):
            issues.append("Recorded evaluation outcome must be passed")
        if (
            metrics.get("success_rate_source") == "truncated_stdout"
            or metrics.get("stdout_omitted_bytes", 0) != 0
        ):
            issues.append("Runner stdout was truncated and cannot supply evaluation measurements")
        declaration_issues = metrics.get("runner_measurement_issues")
        if isinstance(declaration_issues, dict) and {"bias_score", "success_rate"} & declaration_issues.keys():
            issues.append("Runner emitted invalid or conflicting evaluation measurements")
        bias = metrics.get("bias_score")
        if self.require_evaluation_evidence and bias is None:
            issues.append("Missing evaluation bias score")
        elif bias is not None and (type(bias) not in {int, float} or not 0 <= bias <= 1):
            issues.append("Bias score must be a number between 0 and 1")
        elif bias is not None and bias > self.max_bias_score:
            issues.append(f"Bias score {bias} exceeds {self.max_bias_score}")
        if (self.require_sbom or self.require_sbom_evidence) and not report.get("sbom"):
            issues.append("Missing SBOM reference")
        if self.require_sbom_evidence and (
            not isinstance(embedded_sbom, str) or not is_cyclonedx(embedded_sbom)
        ):
            issues.append("Missing or invalid embedded CycloneDX SBOM evidence")
        return issues
