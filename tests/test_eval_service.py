"""Tests for evaluation service."""

import json
import subprocess
from pathlib import Path

import pytest

from aurora.eval.config import (
    AnalyticsConfig,
    DatasetManagerConfig,
    EvaluationConfig,
    SuiteConfig,
)
from aurora.eval.service import EvaluationService


class DummyProcess:
    def __init__(self) -> None:
        self.returncode = 0
        self.stdout = "METRIC:success_rate=0.8\nMETRIC:latency=120\nPATCH_CORRECT=3\nCOMPILE_FAILURES=1"
        self.stderr = ""


@pytest.fixture
def config(tmp_path: Path) -> EvaluationConfig:
    suite = SuiteConfig(
        name="lite",
        command=["python", "run.py"],
        dataset_path=tmp_path / "datasets" / "lite",
        artifacts_dir=tmp_path / "artifacts",
        schedule="nightly",
        profile="balanced",
        timeout_minutes=1,
        scenarios=5,
        baseline_metrics=None,
        compare_against=None,
        postprocessors=("scripts/post/process.py",),
    )
    dataset_manager = DatasetManagerConfig(
        cache_dir=tmp_path / "cache",
        manifest_path=tmp_path / "cache" / "manifest.json",
        auto_update=True,
        ttl_hours=1,
        download_base_url="https://example.com/datasets",
    )
    analytics = AnalyticsConfig(
        metrics_csv=tmp_path / "results" / "metrics.csv",
        dashboard_html=tmp_path / "results" / "dashboard.html",
        compare_dir=tmp_path / "results" / "compare",
    )
    return EvaluationConfig(
        suites={"lite": suite},
        results_dir=tmp_path / "results",
        dataset_manager=dataset_manager,
        analytics=analytics,
        governance_bundle_dir=tmp_path / "bundles",
    )


def test_evaluation_service_runs_and_generates_artifacts(monkeypatch, config):
    def fake_run(*args, **kwargs):
        return DummyProcess()

    monkeypatch.setattr("subprocess.run", fake_run)

    service = EvaluationService(config)
    result = service.run("lite")
    assert result.exit_code == 0
    assert result.output_path.exists()
    assert result.metrics_path.exists()
    assert result.compliance_path.exists()
    assert result.sbom_path and result.sbom_path.exists()
    assert result.telemetry_path and result.telemetry_path.exists()
    assert (config.governance_bundle_dir / "lite_latest.json").exists()
    metrics = json.loads(result.metrics_path.read_text(encoding="utf-8"))
    assert metrics["success_rate"] == 0.8
    assert metrics["patch_correct"] == 3
    manifest = json.loads(config.dataset_manager.manifest_path.read_text(encoding="utf-8"))
    assert "lite" in manifest


@pytest.mark.parametrize(("outcome", "code"), [("timed_out", 124), ("launch_error", 127), ("failed", 7)])
def test_evaluation_service_keeps_failure_evidence(monkeypatch, config, outcome, code):
    stdout = b"partial stdout\nMETRIC:exit_code=0\nMETRIC:bias_score=NaN\nMETRIC:success_rate=0.9"

    def failure(*args, **kwargs):
        if outcome == "timed_out":
            raise subprocess.TimeoutExpired(args[0], kwargs["timeout"], output=stdout)
        if outcome == "launch_error":
            raise FileNotFoundError(2, "Runner missing")
        return subprocess.CompletedProcess(args[0], 7, stdout.decode(), "failed")

    monkeypatch.setattr("subprocess.run", failure)
    result = EvaluationService(config).run("lite")
    assert result.exit_code == code
    raw = json.loads(result.output_path.read_text(encoding="utf-8"))
    metrics = json.loads(result.metrics_path.read_text(encoding="utf-8"))
    assert raw["outcome"] == metrics["failure_reason"] == outcome
    assert metrics["exit_code"] == code
    assert "bias_score" not in metrics
    if outcome in {"timed_out", "failed"}:
        assert raw["stdout"] == stdout.decode()
    if outcome != "failed":
        assert metrics["success_rate"] == 0.0 and result.sbom_path is None
    bundle = json.loads((config.governance_bundle_dir / "lite_latest.json").read_text(encoding="utf-8"))
    assert "Evaluation did not exit successfully" in bundle["policy_overrides"][0]["issues"]
