"""Evaluation service for running SWE-Bench suites and logging results."""

from __future__ import annotations

import json
import logging
import math
import os
import sqlite3
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any, Optional
from uuid import uuid4

from aurora import __version__
from aurora.files import file_sha256, write_atomic

from ..governance.bundle import assemble_bundle
from ..governance.compliance import CompliancePolicy
from ..governance.sbom import is_cyclonedx
from ..planner.pdca import PDCAEntry
from .analytics import diff_sbom, export_metrics_csv, generate_dashboard
from .config import EvaluationConfig, SuiteConfig
from .dataset_manager import DatasetManager
from .measurements import valid_success_rate

LOGGER = logging.getLogger(__name__)
RUNNER_MEASUREMENTS = {"success_rate", "bias_score"}


def _open_runner_output(path: str, flags: int) -> int:
    return os.open(path, flags | getattr(os, "O_TEMPORARY", 0))


def _read_runner_output(path: str, limit: int) -> tuple[str, int]:
    # Open a separate handle so reading cannot move a descendant's write position.
    with open(path, "rb", opener=_open_runner_output) as stream:
        size = os.fstat(stream.fileno()).st_size
        captured = stream.read(min(size, limit))
    output = captured.decode("utf-8", errors="replace")
    return output.replace("\r\n", "\n").replace("\r", "\n"), size - len(captured)


@dataclass(slots=True)
class EvaluationResult:
    suite: str
    exit_code: int
    output_path: Path
    metrics_path: Path
    compliance_path: Path
    sbom_path: Optional[Path]
    telemetry_path: Optional[Path]
    governance_bundle_path: Path | None = None
    governance_bundle_sha256: str | None = None

    @property
    def artifact_paths(self) -> dict[str, Path]:
        paths = {
            "raw": self.output_path,
            "metrics": self.metrics_path,
            "compliance": self.compliance_path,
        }
        if self.telemetry_path is not None:
            paths["telemetry"] = self.telemetry_path
        if self.sbom_path is not None:
            paths["sbom"] = self.sbom_path
        return paths


class EvaluationService:
    def __init__(self, config: EvaluationConfig) -> None:
        self._config = config
        self._dataset_manager = DatasetManager(config.dataset_manager)
        self._compliance_policy = CompliancePolicy(max_bias_score=0.2)

    def run(self, suite_name: str) -> EvaluationResult:
        if suite_name not in self._config.suites:
            raise ValueError(f"Unknown evaluation suite {suite_name}")
        suite = self._config.suites[suite_name]
        self._dataset_manager.ensure(suite)
        suite.artifacts_dir.mkdir(parents=True, exist_ok=True)
        self._config.results_dir.mkdir(parents=True, exist_ok=True)
        started = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
        run_id = f"{started}-{uuid4().hex}"
        PDCAEntry(
            phase="Check",
            event="evaluation_start",
            payload={
                "suite": suite_name,
                "schedule": suite.schedule,
                "profile": suite.profile,
                "run_id": run_id,
                "scenarios": suite.scenarios,
            },
        )
        result_path = suite.artifacts_dir / f"{suite_name}_{run_id}_raw.json"
        metrics_path = self._config.results_dir / f"{suite_name}_{run_id}_metrics.json"
        compliance_path = suite.artifacts_dir / f"{suite_name}_{run_id}_compliance.json"
        execution = {
            "producer": {"package": "aurora-se", "version": __version__},
            "runner_kind": "configured_subprocess",
        }
        raw_result = {
            **self._run_command(suite),
            **execution,
            "suite": suite_name,
            "profile": suite.profile,
            "run_id": run_id,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        write_atomic(result_path, json.dumps(raw_result, indent=2).encode("utf-8"))
        metrics = self._compute_metrics(raw_result, suite)
        write_atomic(metrics_path, json.dumps(metrics, indent=2, allow_nan=False).encode("utf-8"))
        sbom_path, sbom_status = (
            self._archive_sbom(suite, run_id)
            if raw_result["outcome"] in {"passed", "failed"}
            else (None, "runner_unavailable")
        )
        telemetry_path = self._write_telemetry_snapshot(suite, raw_result, metrics)
        compliance_report = self._build_compliance_report(
            suite, metrics, sbom_path, sbom_status, telemetry_path
        )
        compliance_report.update(execution)
        write_atomic(compliance_path, json.dumps(compliance_report, indent=2).encode("utf-8"))

        issues = self._evaluate_compliance(compliance_report)
        PDCAEntry(
            phase="Check",
            event="evaluation_complete",
            payload={
                "suite": suite_name,
                "exit_code": raw_result["exit_code"],
                "metrics": metrics,
                "compliance": compliance_report,
                "run_id": run_id,
                **execution,
                "planner_version": "unknown",
                "executor_version": "unknown",
                "reward_stats": self._reward_snapshot(),
                "compliance_issues": issues,
            },
        )
        self._dataset_manager.record_result(suite, run_id, metrics)
        result = EvaluationResult(
            suite=suite_name,
            exit_code=raw_result["exit_code"],
            output_path=result_path,
            metrics_path=metrics_path,
            compliance_path=compliance_path,
            sbom_path=sbom_path,
            telemetry_path=telemetry_path,
        )
        result.governance_bundle_path, result.governance_bundle_sha256 = self._publish_governance_bundle(
            suite,
            run_id,
            compliance_report,
            issues,
            sbom_path,
            {role: file_sha256(path) for role, path in result.artifact_paths.items()},
        )
        try:
            export_metrics_csv(self._config.results_dir, self._config.analytics.metrics_csv)
            generate_dashboard(self._config.results_dir, self._config.analytics.dashboard_html)
            self._diff_sbom(suite, sbom_path)
        except (OSError, sqlite3.OperationalError, ValueError, TypeError):
            LOGGER.warning("Could not refresh derived analytics for evaluation %s", run_id)
        return result

    @staticmethod
    def _run_command(suite: SuiteConfig) -> dict[str, Any]:
        # Files allow the direct child's deadline to expire even when a helper inherits
        # stdout or stderr and remains alive.
        with NamedTemporaryFile() as stdout, NamedTemporaryFile() as stderr:
            try:
                process = subprocess.run(
                    suite.command,
                    cwd=suite.dataset_path,
                    stdout=stdout,
                    stderr=stderr,
                    timeout=suite.timeout_minutes * 60,
                    check=False,
                )
                exit_code = process.returncode
                outcome = "passed" if exit_code == 0 else "failed"
            except subprocess.TimeoutExpired:
                exit_code, outcome = 124, "timed_out"
            except OSError as exc:
                return {
                    "exit_code": 127,
                    "outcome": "launch_error",
                    "stdout": "",
                    "stderr": exc.strerror or "",
                    "stdout_omitted_bytes": 0,
                    "stderr_omitted_bytes": 0,
                }
            stdout_text, stdout_omitted = _read_runner_output(stdout.name, suite.log_capture_bytes)
            stderr_text, stderr_omitted = _read_runner_output(stderr.name, suite.log_capture_bytes)
            return {
                "exit_code": exit_code,
                "outcome": outcome,
                "stdout": stdout_text,
                "stderr": stderr_text,
                "stdout_omitted_bytes": stdout_omitted,
                "stderr_omitted_bytes": stderr_omitted,
            }

    def _compute_metrics(self, raw_result: dict[str, Any], suite: SuiteConfig) -> dict[str, Any]:
        stdout_omitted = raw_result.get("stdout_omitted_bytes", 0)
        stdout = "" if stdout_omitted else raw_result.get("stdout", "")
        metrics: dict[str, Any] = {
            "suite": raw_result.get("suite"),
            "profile": raw_result.get("profile"),
            "run_id": raw_result.get("run_id"),
            "exit_code": raw_result.get("exit_code"),
            "outcome": raw_result["outcome"],
            "timestamp": raw_result.get("timestamp"),
        }
        if raw_result["outcome"] != "passed":
            metrics["failure_reason"] = raw_result["outcome"]
        for field in ("stdout_omitted_bytes", "stderr_omitted_bytes"):
            if raw_result.get(field):
                metrics[field] = raw_result[field]
        reserved = {
            *metrics, "failure_reason", "baseline", "compare_against",
            "success_rate_source", "reported_success_rate", "stdout_omitted_bytes", "stderr_omitted_bytes",
            "runner_measurement_issues",
            "producer", "runner_kind", "planner_version", "executor_version",
        }
        measurement_issues: dict[str, str] = {}
        for line in stdout.splitlines():
            parsed: Any
            if line.startswith("METRIC:"):
                key, _, value = line.removeprefix("METRIC:").partition("=")
                key = key.strip()
                try:
                    parsed = float(value)
                except ValueError:
                    LOGGER.debug("Failed to parse metric line")
                    parsed = None
            elif "=" in line and line.split("=", 1)[0].isupper():
                key, value = line.split("=", 1)
                key, parsed = key.lower(), self._coerce_number(value.strip())
            else:
                continue
            normalized_key = key.strip().lower()
            if not normalized_key or normalized_key in reserved:
                continue
            if normalized_key in RUNNER_MEASUREMENTS:
                measurement = valid_success_rate(parsed)
                if measurement is None:
                    measurement_issues[normalized_key] = "invalid_declaration"
                elif normalized_key in metrics and metrics[normalized_key] != measurement:
                    measurement_issues.setdefault(normalized_key, "conflicting_declarations")
                else:
                    metrics[normalized_key] = measurement
            elif parsed is not None and (not isinstance(parsed, float) or math.isfinite(parsed)):
                metrics[key] = parsed
        if measurement_issues:
            for key in measurement_issues:
                metrics.pop(key, None)
            metrics["runner_measurement_issues"] = dict(sorted(measurement_issues.items()))
        rate = valid_success_rate(metrics.get("success_rate"))
        exit_success = raw_result["exit_code"] == 0
        if rate is not None and raw_result["outcome"] in {"passed", "failed"}:
            metrics["success_rate"] = rate
            metrics["success_rate_source"] = "reported" if exit_success else "partial_report"
        else:
            metrics["success_rate"] = float(exit_success)
            metrics["success_rate_source"] = "truncated_stdout" if stdout_omitted else "runner_exit"
        if raw_result["outcome"] in {"timed_out", "launch_error"}:
            metrics["failures"] = 1
        metrics.setdefault("failures", 0 if exit_success else 1)
        metrics["baseline"] = str(suite.baseline_metrics) if suite.baseline_metrics else None
        metrics["compare_against"] = suite.compare_against
        return metrics

    @staticmethod
    def _coerce_number(value: str) -> Any:
        try:
            if value.isdigit():
                return int(value)
            return float(value)
        except ValueError:
            return value

    def _build_compliance_report(
        self,
        suite: SuiteConfig,
        metrics: dict[str, Any],
        sbom_path: Optional[Path],
        sbom_status: str,
        telemetry_path: Optional[Path],
    ) -> dict[str, Any]:
        return {
            "suite": suite.name,
            "profile": suite.profile,
            "schedule": suite.schedule,
            "metrics": metrics,
            "sbom": str(sbom_path) if sbom_path else None,
            "sbom_evidence_status": sbom_status,
            "telemetry": str(telemetry_path) if telemetry_path else None,
            "postprocessors": suite.postprocessors,
        }

    def _archive_sbom(self, suite: SuiteConfig, run_id: str) -> tuple[Path | None, str]:
        if suite.sbom_source is None:
            return None, "not_configured"
        source = suite.dataset_path / suite.sbom_source
        try:
            data = source.read_bytes()
        except FileNotFoundError:
            return None, "missing"
        except OSError:
            return None, "unreadable"
        if not is_cyclonedx(data):
            return None, "invalid"
        sbom_dir = suite.artifacts_dir / "sbom"
        sbom_dir.mkdir(parents=True, exist_ok=True)
        sbom_path = sbom_dir / f"{suite.name}_{run_id}.json"
        write_atomic(sbom_path, data)
        return sbom_path, "provided"

    def _write_telemetry_snapshot(self, suite: SuiteConfig, raw_result: dict[str, Any], metrics: dict[str, Any]) -> Path:
        telemetry_dir = suite.artifacts_dir / "telemetry"
        telemetry_dir.mkdir(parents=True, exist_ok=True)
        telemetry_path = telemetry_dir / f"{suite.name}_{raw_result['run_id']}.jsonl"
        entry = json.dumps({"raw": raw_result, "metrics": metrics}, ensure_ascii=False)
        write_atomic(telemetry_path, (entry + "\n").encode("utf-8"))
        return telemetry_path

    def _diff_sbom(self, suite: SuiteConfig, current: Optional[Path]) -> None:
        if not current:
            return
        sbom_dir = suite.artifacts_dir / "sbom"
        previous_files = sorted(
            (path for path in sbom_dir.glob(f"{suite.name}_*.json") if path.name < current.name),
            reverse=True,
        )
        prev = None
        for path in previous_files:
            try:
                if is_cyclonedx(path.read_bytes()):
                    prev = path
                    break
            except OSError:
                continue
        compare_dir = self._config.analytics.compare_dir
        compare_dir.mkdir(parents=True, exist_ok=True)
        output = compare_dir / f"{suite.name}_sbom_diff.json"
        diff_sbom(prev, current, output)

    def _reward_snapshot(self) -> dict[str, Any]:
        reward_log = Path("artifacts/reward_reports/latest_reward.json")
        if reward_log.exists():
            try:
                return json.loads(reward_log.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                return {}
        return {}

    def _evaluate_compliance(self, report: dict[str, Any]) -> list[str]:
        return self._compliance_policy.evaluate(report)

    def _publish_governance_bundle(
        self,
        suite: SuiteConfig,
        run_id: str,
        report: dict[str, Any],
        issues: list[str],
        sbom_path: Path | None,
        artifact_digests: dict[str, str],
    ) -> tuple[Path, str]:
        bundle_path = suite.artifacts_dir / f"{suite.name}_{run_id}_governance.json"
        assemble_bundle(
            bundle_path,
            report,
            overrides=[{"issues": issues}] if issues else None,
            sbom_path=sbom_path,
            evaluation_artifact_digests=artifact_digests,
        )
        data = bundle_path.read_bytes()
        latest = self._config.governance_bundle_dir / f"{suite.name}_latest.json"
        try:
            write_atomic(latest, data)
        except OSError:
            LOGGER.warning("Could not refresh latest governance alias for evaluation %s", run_id)
        return bundle_path, sha256(data).hexdigest()
