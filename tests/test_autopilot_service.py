"""Tests for autopilot service."""

import json
import sys
from pathlib import Path

import pytest

from aurora.autopilot import AutopilotConfig, AutopilotService
from aurora.session import SessionManager


@pytest.fixture
def config(tmp_path: Path) -> AutopilotConfig:
    eval_config = tmp_path / "eval.yaml"
    results_dir = tmp_path / "results"
    dataset_dir = tmp_path / "dataset"
    dataset_dir.mkdir(parents=True)
    command = json.dumps([sys.executable, "-c", "raise SystemExit(7)"])
    eval_config.write_text(
        f"""
results_dir: {results_dir.as_posix()}
governance_bundle_dir: {(tmp_path / "governance").as_posix()}
defaults:
  artifacts: {(tmp_path / "artifacts").as_posix()}
analytics:
  metrics_csv: {(results_dir / "metrics.csv").as_posix()}
  dashboard_html: {(results_dir / "dashboard.html").as_posix()}
  compare_dir: {(results_dir / "compare").as_posix()}
dataset_manager:
  cache_dir: {(tmp_path / "cache").as_posix()}
  manifest_path: {(tmp_path / "cache" / "manifest.json").as_posix()}
  auto_update: false
  ttl_hours: 1
suites:
  lite:
    command: {command}
    dataset: {dataset_dir.as_posix()}
""",
        encoding="utf-8",
    )
    return AutopilotConfig(
        session_root=tmp_path / "sessions",
        plan_config=Path("configs/model.yaml"),
        executor_config=Path("configs/ci_profiles.yaml"),
        reward_config=Path("configs/reward.yaml"),
        evaluation_config=eval_config,
        plugins=(),
    )


def test_autopilot_service_dry_run(config, tmp_path: Path) -> None:
    service = AutopilotService(config, session_manager=SessionManager(tmp_path / "sessions"))
    report = service.run(task="demo", dry_run=True)
    assert "plan" in report.artifacts
    assert report.artifacts["plan"].exists()
    assert report.duration_seconds >= 0
    assert report.evaluation_outcome == "skipped" and report.evaluation_exit_code is None
    dry = json.loads(report.artifacts["evaluation"].read_bytes())
    assert dry == {"suite": "lite", "outcome": "skipped", "reason": "dry_run"}
    assert not list((tmp_path / "results").glob("*_metrics.json"))


def test_autopilot_retains_failed_evaluation_receipt(config) -> None:
    report = AutopilotService(config).run(task="fixture", dry_run=False)
    assert report.evaluation_outcome == "failed" and report.evaluation_exit_code == 7
    evaluation = json.loads(report.artifacts["evaluation"].read_bytes())
    bundle = json.loads(report.artifacts["governance"].read_bytes())
    assert evaluation["exit_code"] == bundle["evaluation"]["metrics"]["exit_code"] == 7


def test_autopilot_phase_budget_stops_before_evaluation(config) -> None:
    report = AutopilotService(config).run(task="fixture", dry_run=False, max_iterations=3)
    assert report.steps == ["plan", "apply", "reward"]
    assert report.evaluation_outcome == "not_run" and "evaluation" not in report.artifacts
