"""Tests for evaluation service."""

import json
import subprocess
import sys
import time
from csv import DictReader
from hashlib import sha256
from pathlib import Path

import pytest
from typer.testing import CliRunner

from aurora import __version__
from aurora.eval.config import (
    AnalyticsConfig,
    DatasetManagerConfig,
    EvaluationConfig,
    SuiteConfig,
)
from aurora.eval.service import EvaluationService
from aurora.governance.integrity import verify_manifest
from aurora.telemetry.pdca import PDCAEntry
from cli.main import app


class DummyProcess:
    def __init__(self) -> None:
        self.returncode = 0
        self.stdout = (
            "METRIC:success_rate=0.8\nMETRIC:latency=120\nPATCH_CORRECT=3\nCOMPILE_FAILURES=1"
        )
        self.stderr = ""


def _emit_process(process, *, stdout, stderr, **_kwargs):
    for stream, content in ((stdout, process.stdout), (stderr, process.stderr)):
        stream.write(content.encode("utf-8"))
        stream.flush()
    return process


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
    workspace = config.results_dir.parent
    monkeypatch.chdir(workspace)
    legacy = {"planner_version": "main", "executor_version": "main"}
    PDCAEntry("Check", "evaluation_complete", legacy)
    suite = config.suites["lite"]
    private_argument = "synthetic-private-runner-argument"
    suite.command.append(private_argument)
    suite.sbom_source = Path("real-sbom.json")
    suite.dataset_path.mkdir(parents=True)
    document = b'{"bomFormat":"CycloneDX", "specVersion":"1.6", "version":1, "components":[{"name":"demo","type":"library"}]}\n'
    (suite.dataset_path / suite.sbom_source).write_bytes(document)

    def fake_run(*args, **kwargs):
        process = DummyProcess()
        process.stdout += "\nPRODUCER=fixture value\nRUNNER_KIND=fixture value"
        return _emit_process(process, **kwargs)

    monkeypatch.setattr("subprocess.run", fake_run)

    service = EvaluationService(config)
    result = service.run("lite")
    assert result.exit_code == 0
    assert result.output_path.exists()
    assert result.metrics_path.exists()
    assert result.compliance_path.exists()
    assert result.sbom_path and result.sbom_path.read_bytes() == document
    assert result.telemetry_path and result.telemetry_path.exists()
    assert (config.governance_bundle_dir / "lite_latest.json").exists()
    metrics = json.loads(result.metrics_path.read_text(encoding="utf-8"))
    assert metrics["success_rate"] == 0.8
    assert metrics["success_rate_source"] == "reported"
    assert metrics["patch_correct"] == 3
    assert "producer" not in metrics and "runner_kind" not in metrics
    manifest = json.loads(config.dataset_manager.manifest_path.read_text(encoding="utf-8"))
    assert "lite" in manifest
    bundle = json.loads(
        (config.governance_bundle_dir / "lite_latest.json").read_text(encoding="utf-8")
    )
    assert bundle["evaluation"]["sbom_evidence_status"] == "provided"
    assert json.loads(bundle["sbom_status"]) == json.loads(document)
    assert verify_manifest(bundle) == []
    raw = json.loads(result.output_path.read_bytes())
    execution = {
        "producer": {"package": "aurora-se", "version": __version__},
        "runner_kind": "configured_subprocess",
    }
    for receipt in (raw, bundle["evaluation"]):
        assert {key: receipt[key] for key in execution} == execution
        assert private_argument not in json.dumps(receipt)
    history = workspace / "telemetry/pdca.jsonl"
    completed = [
        row["payload"]
        for line in history.read_bytes().splitlines()
        if (row := json.loads(line))["event"] == "evaluation_complete"
    ]
    assert completed[0] == legacy
    assert completed[1]["planner_version"] == completed[1]["executor_version"] == "unknown"
    assert {key: completed[1][key] for key in execution} == execution
    assert private_argument not in json.dumps(completed[1])
    export = workspace / "artifacts/pdca-export.jsonl"
    exported = CliRunner().invoke(app, [
        "telemetry", "export", "--source", str(history), "--destination", str(export)
    ])
    assert exported.exit_code == 0, exported.output
    assert export.read_bytes() == history.read_bytes()


@pytest.mark.parametrize("status", ["not_configured", "missing", "invalid"])
def test_missing_or_invalid_sbom_is_not_reported_as_evidence(monkeypatch, config, status):
    suite = config.suites["lite"]
    if status != "not_configured":
        suite.sbom_source = Path("supplied.json")
        if status == "invalid":
            suite.dataset_path.mkdir(parents=True)
            (suite.dataset_path / suite.sbom_source).write_text(
                '{"suite":"lite"}', encoding="utf-8"
            )
    monkeypatch.setattr("subprocess.run", lambda *args, **kwargs: _emit_process(DummyProcess(), **kwargs))
    result = EvaluationService(config).run("lite")
    assert result.exit_code == 0 and result.sbom_path is None
    bundle = json.loads(
        (config.governance_bundle_dir / "lite_latest.json").read_text(encoding="utf-8")
    )
    assert bundle["evaluation"]["sbom_evidence_status"] == status
    assert "sbom_status" not in bundle
    assert "Missing SBOM reference" in bundle["policy_overrides"][0]["issues"]


@pytest.mark.parametrize(
    ("outcome", "code"), [("timed_out", 124), ("launch_error", 127), ("failed", 7)]
)
def test_evaluation_service_keeps_failure_evidence(monkeypatch, config, outcome, code):
    stdout = b"partial stdout\nMETRIC:exit_code=0\nMETRIC:bias_score=NaN\nMETRIC:success_rate=0.9"

    def failure(*args, **kwargs):
        if outcome == "timed_out":
            kwargs["stdout"].write(stdout)
            kwargs["stdout"].flush()
            raise subprocess.TimeoutExpired(args[0], kwargs["timeout"])
        if outcome == "launch_error":
            raise FileNotFoundError(2, "Runner missing")
        return _emit_process(subprocess.CompletedProcess(args[0], 7, stdout.decode(), "failed"), **kwargs)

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
    assert metrics["success_rate_source"] == ("partial_report" if outcome == "failed" else "runner_exit")
    bundle = json.loads(
        (config.governance_bundle_dir / "lite_latest.json").read_text(encoding="utf-8")
    )
    assert "Evaluation did not exit successfully" in bundle["policy_overrides"][0]["issues"]


@pytest.mark.parametrize("output", ["only a status message", "METRIC: success_rate=2"])
def test_unmeasured_success_remains_a_runner_exit_proxy(config, output):
    suite = config.suites["lite"]
    suite.command = [
        sys.executable,
        "-c",
        f"print({output!r});print('METRIC: reported_success_rate=1')",
    ]
    result = EvaluationService(config).run(suite.name)
    metrics = json.loads(result.metrics_path.read_bytes())
    assert result.exit_code == 0
    assert metrics["success_rate"] == 1.0
    assert metrics["success_rate_source"] == "runner_exit"
    assert "reported_success_rate" not in metrics


@pytest.mark.parametrize("overflow", ["stdout", "stderr"])
def test_runner_output_limit_preserves_exit_and_suppresses_incomplete_measurements(config, overflow):
    suite = config.suites["lite"]
    suite.log_capture_bytes = 128
    markers = b"METRIC:success_rate=0.6\nMETRIC:bias_score=0.05\n"
    stdout = markers.ljust(128, b"x")
    stderr = b"y" * 128
    if overflow == "stdout":
        stdout += b"\nMETRIC:success_rate=0.01\n"
    else:
        stderr += b"unrecorded"
    suite.command = [
        sys.executable, "-c",
        f"import sys;sys.stdout.buffer.write({stdout!r});sys.stderr.buffer.write({stderr!r})",
    ]
    result = EvaluationService(config).run(suite.name)
    assert result.exit_code == 0
    raw = json.loads(result.output_path.read_bytes())
    metrics = json.loads(result.metrics_path.read_bytes())
    bundle = json.loads(result.governance_bundle_path.read_bytes())
    telemetry = json.loads(result.telemetry_path.read_bytes())
    assert raw["stdout"] == stdout[:128].decode()
    assert raw["stderr"] == stderr[:128].decode()
    assert raw["stdout_omitted_bytes"] == len(stdout) - 128
    assert raw["stderr_omitted_bytes"] == len(stderr) - 128
    assert verify_manifest(bundle) == []
    assert bundle["evaluation"]["metrics"] == telemetry["metrics"] == metrics
    assert metrics[overflow + "_omitted_bytes"] > 0
    if overflow == "stdout":
        assert metrics["success_rate_source"] == "truncated_stdout"
        assert metrics["success_rate"] == 1.0 and "bias_score" not in metrics
        assert any("Runner stdout was truncated" in issue for issue in bundle["policy_overrides"][0]["issues"])
    else:
        assert metrics["success_rate_source"] == "reported"
        assert metrics["success_rate"] == 0.6 and metrics["bias_score"] == 0.05


@pytest.mark.parametrize(
    ("prefix", "suffix", "expected"),
    [
        (
            ["METRIC:success_rate=0.2", "METRIC:bias_score=0.8"],
            ["SUCCESS_RATE=0.75", "BIAS_SCORE=0.01"],
            {"bias_score": "conflicting_declarations", "success_rate": "conflicting_declarations"},
        ),
        (
            ["SUCCESS_RATE=0.75", "BIAS_SCORE=0.01"],
            ["METRIC:success_rate=0.2", "METRIC:bias_score=0.8"],
            {"bias_score": "conflicting_declarations", "success_rate": "conflicting_declarations"},
        ),
        (
            ["METRIC:success_rate=missing", "METRIC:bias_score=NaN"],
            ["SUCCESS_RATE=0.75", "BIAS_SCORE=0.01"],
            {"bias_score": "invalid_declaration", "success_rate": "invalid_declaration"},
        ),
        (
            ["METRIC:SUCCESS_RATE=.75", "METRIC:bias_score=.01"],
            ["SUCCESS_RATE=0.750", "BIAS_SCORE=0.010"],
            {},
        ),
        (
            ["METRIC:success_rate=0.2"],
            ["SUCCESS_RATE=0.75", "BIAS_SCORE=0.01"],
            {"success_rate": "conflicting_declarations"},
        ),
        (
            ["METRIC:bias_score=0.8"],
            ["SUCCESS_RATE=0.75", "BIAS_SCORE=0.01"],
            {"bias_score": "conflicting_declarations"},
        ),
    ],
)
def test_runner_declarations_reach_analytics_and_strict_policy(config, prefix, suffix, expected):
    suite = config.suites["lite"]
    suite.sbom_source = Path("fixture-inventory.json")
    suite.dataset_path.mkdir(parents=True)
    (suite.dataset_path / suite.sbom_source).write_text(
        json.dumps({
            "bomFormat": "CycloneDX", "specVersion": "1.6", "version": 1,
            "components": [{"name": "synthetic fixture", "type": "library"}],
        }), encoding="utf-8", newline="",
    )
    declared = "\n".join([*prefix, *suffix])
    suite.command = [sys.executable, "-c", f"print({declared!r})"]
    result = EvaluationService(config).run(suite.name)
    assert result.exit_code == 0
    metrics = json.loads(result.metrics_path.read_bytes())
    assert metrics.get("runner_measurement_issues", {}) == expected
    with config.analytics.metrics_csv.open(encoding="utf-8", newline="") as stream:
        row, = DictReader(stream)
    assert row["reported_success_rate"] == ("" if "success_rate" in expected else "0.75")
    assert metrics.get("bias_score") == (None if "bias_score" in expected else 0.01)
    assert result.governance_bundle_path is not None
    bundle = json.loads(result.governance_bundle_path.read_bytes())
    assert bundle["evaluation"]["metrics"] == metrics
    assert verify_manifest(bundle) == []
    policy = CliRunner().invoke(app, [
        "governance", "policy", str(result.governance_bundle_path),
        "--expected-sha256", result.governance_bundle_sha256, "--require-integrity",
        "--require-sbom-evidence", "--require-evaluation-evidence",
    ])
    assert policy.exit_code == int(bool(expected)), policy.output
    if expected:
        assert "Runner emitted invalid or conflicting evaluation measurements" in policy.stdout


def test_analytics_error_does_not_hide_runner_outcome_or_evidence(monkeypatch, config, caplog):
    def interrupted_export(*_args):
        raise OSError("simulated export failure")

    monkeypatch.setattr("aurora.eval.service.export_metrics_csv", interrupted_export)
    process = subprocess.CompletedProcess([], 7, "METRIC:success_rate=0", "fixture")
    monkeypatch.setattr("subprocess.run", lambda *args, **kwargs: _emit_process(process, **kwargs))
    result = EvaluationService(config).run("lite")
    assert result.exit_code == 7
    assert (config.governance_bundle_dir / "lite_latest.json").is_file()
    assert config.dataset_manager.manifest_path.is_file()
    assert "Could not refresh derived analytics" in caplog.text


def test_each_run_preserves_its_own_governance_bytes(monkeypatch, config):
    processes = iter([DummyProcess(), subprocess.CompletedProcess([], 7, "", "fixture")])
    monkeypatch.setattr("subprocess.run", lambda *args, **kwargs: _emit_process(next(processes), **kwargs))
    service = EvaluationService(config)
    first = service.run("lite")
    assert first.governance_bundle_path is not None
    bytes_before = first.governance_bundle_path.read_bytes()
    second = service.run("lite")
    assert (
        second.governance_bundle_path is not None
        and second.governance_bundle_path != first.governance_bundle_path
    )
    assert first.governance_bundle_path.read_bytes() == bytes_before
    assert first.governance_bundle_sha256 == sha256(bytes_before).hexdigest()
    latest = config.governance_bundle_dir / "lite_latest.json"
    assert latest.read_bytes() == second.governance_bundle_path.read_bytes()
    assert json.loads(bytes_before)["evaluation"]["metrics"]["exit_code"] == 0
    assert json.loads(latest.read_bytes())["evaluation"]["metrics"]["exit_code"] == 7


def test_latest_alias_failure_leaves_run_bundle_available(monkeypatch, config, caplog):
    from aurora.files import write_atomic

    def alias_failure(path, data):
        if path.name == "lite_latest.json":
            raise PermissionError("fixture alias unavailable")
        write_atomic(path, data)

    monkeypatch.setattr("aurora.eval.service.write_atomic", alias_failure)
    monkeypatch.setattr("subprocess.run", lambda *args, **kwargs: _emit_process(DummyProcess(), **kwargs))
    result = EvaluationService(config).run("lite")
    assert result.exit_code == 0 and result.governance_bundle_path is not None
    assert verify_manifest(json.loads(result.governance_bundle_path.read_bytes())) == []
    assert "Could not refresh latest governance alias" in caplog.text


def test_actual_runner_timeout_preserves_partial_output(config):
    suite = config.suites["lite"]
    suite.timeout_minutes = 0.02
    program = "import time\nprint('runner entered', flush=True)\ntime.sleep(6)"
    suite.command = [sys.executable, "-c", program]
    result = EvaluationService(config).run(suite.name)
    assert result.exit_code == 124
    raw = json.loads(result.output_path.read_bytes())
    assert raw["outcome"] == "timed_out" and "runner entered" in raw["stdout"]
    assert result.governance_bundle_path and result.governance_bundle_path.is_file()


def test_runner_deadline_does_not_wait_for_inherited_output_handles(tmp_path, config):
    suite = config.suites["lite"]
    suite.timeout_minutes = 0.025
    started, release, finished = (tmp_path / name for name in ("started", "release", "finished"))
    helper = (
        "from pathlib import Path\n"
        "import time\n"
        f"Path({str(started)!r}).touch()\n"
        "end = time.monotonic() + 5\n"
        f"while not Path({str(release)!r}).exists() and time.monotonic() < end:\n"
        "    time.sleep(0.02)\n"
        f"Path({str(finished)!r}).touch()\n"
    )
    program = (
        "import subprocess, sys, time\n"
        "print('runner stdout', flush=True)\n"
        "print('runner stderr', file=sys.stderr, flush=True)\n"
        f"subprocess.Popen([sys.executable, '-c', {helper!r}])\n"
        "time.sleep(8)\n"
    )
    suite.command = [sys.executable, "-c", program]
    try:
        result = EvaluationService(config).run(suite.name)
        assert started.exists()
        assert not finished.exists()
        assert result.exit_code == 124
        raw = json.loads(result.output_path.read_bytes())
        assert raw["stdout"] == "runner stdout\n" and raw["stderr"] == "runner stderr\n"
        assert result.governance_bundle_path and result.governance_bundle_path.is_file()
    finally:
        release.touch()
        deadline = time.monotonic() + 5
        while started.exists() and not finished.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
