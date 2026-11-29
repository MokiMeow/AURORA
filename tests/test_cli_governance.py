"""Tests for governance CLI."""

import hashlib
import json
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from aurora.governance.integrity import build_manifest
from cli.main import app

runner = CliRunner()


@pytest.fixture
def configured_workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    result = runner.invoke(app, ["init", "--root", str(tmp_path)])
    assert result.exit_code == 0, result.output
    monkeypatch.chdir(tmp_path)


@pytest.mark.usefixtures("configured_workspace")
def test_governance_bundle_and_policy(tmp_path: Path) -> None:
    evaluation = tmp_path / "evaluation.json"
    evaluation.write_text(
        json.dumps(
            {
                "evaluation": {
                    "suite": "lite",
                    "metrics": {"bias_score": 0.01},
                    "sbom": "sbom.json",
                },
                "policy_overrides": [],
            }
        ),
        encoding="utf-8",
    )
    bundle_dest = tmp_path / "bundle.json"
    bundle = runner.invoke(
        app,
        ["governance", "bundle", "--evaluation", str(evaluation), "--output", str(bundle_dest)],
    )
    assert bundle.exit_code == 0
    assert bundle_dest.exists()
    payload = json.loads(bundle_dest.read_text(encoding="utf-8"))
    assert "ethics_charter" in payload
    assert set(payload["integrity"]["sections"]) == payload.keys() - {"integrity"}
    digest = hashlib.sha256(bundle_dest.read_bytes()).hexdigest().upper()
    expected = ["--expected-sha256", digest]
    verify_args = ["governance", "verify", str(bundle_dest)]
    assert runner.invoke(app, [*verify_args, *expected]).exit_code == 0
    legacy_artifact = runner.invoke(app, [*verify_args, "--artifact", f"raw={evaluation}"])
    assert legacy_artifact.exit_code == 1
    assert "Missing evaluation artifact checksums" in legacy_artifact.output

    policy_args = ["governance", "policy", str(bundle_dest), "--require-integrity"]
    assert runner.invoke(app, [*policy_args, *expected]).exit_code == 0

    bundle_dest.write_text(json.dumps(payload, sort_keys=True), encoding="utf-8")
    assert runner.invoke(app, verify_args).exit_code == 0
    reformatted = runner.invoke(app, [*verify_args, *expected])
    assert reformatted.exit_code == 1
    assert "does not match the expected digest" in reformatted.output

    payload["evaluation"]["evaluation"]["metrics"]["bias_score"] = 0.04
    bundle_dest.write_text(json.dumps(payload), encoding="utf-8")
    tampered = runner.invoke(app, policy_args[:-1])
    assert tampered.exit_code == 1
    assert "SHA-256 mismatch for section 'evaluation'" in tampered.output

    del payload["integrity"]
    payload["integrity"] = build_manifest(payload)
    bundle_dest.write_text(json.dumps(payload), encoding="utf-8")
    assert runner.invoke(app, verify_args).exit_code == 0
    assert runner.invoke(app, [*policy_args, *expected]).exit_code == 1

    payload["undeclared"] = "new section"
    del payload["slo_summary"]
    bundle_dest.write_text(json.dumps(payload), encoding="utf-8")
    coverage = runner.invoke(app, verify_args)
    assert coverage.exit_code == 1
    assert "Missing bundle section 'slo_summary'" in coverage.output
    assert "Missing digest for section 'undeclared'" in coverage.output


def test_governance_policy_legacy_and_duplicate_fields(tmp_path: Path) -> None:
    report = tmp_path / "report.json"
    report.write_text('{"evaluation": {"sbom": "sbom.json"}}', encoding="utf-8")
    args = ["governance", "policy", str(report)]
    assert runner.invoke(app, args).exit_code == 0
    required = runner.invoke(app, [*args, "--require-integrity"])
    assert required.exit_code == 1
    assert "Missing integrity manifest" in required.output

    report.write_text('{"evaluation": {"sbom": "first", "sbom": "second"}}', encoding="utf-8")
    duplicate = runner.invoke(app, args)
    assert duplicate.exit_code == 1
    assert "Duplicate JSON field 'sbom'" in duplicate.output


def test_governance_verify_rejects_swapped_run_artifact(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    config = tmp_path / "eval.yaml"
    config.write_text(
        json.dumps(
            {
                "suites": {
                    "fixture": {
                        "dataset": "dataset",
                        "command": [sys.executable, "-c", "print('BIAS_SCORE=0.1')"],
                        "sbom_source": "sbom.json",
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    dataset = tmp_path / "dataset"
    dataset.mkdir()
    (dataset / "sbom.json").write_text(
        '{"bomFormat":"CycloneDX","specVersion":"1.6","version":1,'
        '"components":[{"type":"library","name":"fixture"}]}',
        encoding="utf-8",
    )
    command = ["eval", "run", "fixture", "--config", str(config)]
    first_result = runner.invoke(app, command)
    second_result = runner.invoke(app, command)
    assert first_result.exit_code == second_result.exit_code == 0
    first, _ = json.JSONDecoder().raw_decode(first_result.output)
    second, _ = json.JSONDecoder().raw_decode(second_result.output)
    check = [
        "governance",
        "verify",
        first["governance_bundle"],
        "--expected-sha256",
        first["governance_bundle_sha256"],
    ]
    original = first["artifacts"]
    assert set(original) == {"raw", "metrics", "compliance", "telemetry", "sbom"}

    def verify(files):
        flags = [part for role, path in files.items() for part in ("--artifact", f"{role}={path}")]
        return runner.invoke(app, [*check, *flags])

    assert verify(original).exit_code == 0
    swapped = verify({**original, "raw": second["artifacts"]["raw"]})
    assert swapped.exit_code == 1
    assert "SHA-256 mismatch for evaluation artifact 'raw'" in swapped.output
    missing = verify({role: path for role, path in original.items() if role != "sbom"})
    assert missing.exit_code == 1
    assert "Missing file for evaluation artifact 'sbom'" in missing.output


@pytest.mark.usefixtures("configured_workspace")
def test_governance_compliance() -> None:
    result = runner.invoke(app, ["governance", "compliance"])
    assert result.exit_code == 0
    data = json.loads(result.stdout)
    assert data["framework"].startswith("SOC2")
    assert "summary" in data


@pytest.mark.usefixtures("configured_workspace")
def test_strict_policy_requires_cyclonedx_document_inside_integrity_bundle(tmp_path: Path) -> None:
    source = tmp_path / "evaluation.json"
    source.write_text('{"sbom":"inventory.json","metrics":{"exit_code":0}}', encoding="utf-8")
    output = tmp_path / "bundle.json"
    assemble = ["governance", "bundle", "--evaluation", str(source), "--output", str(output)]
    check = ["governance", "policy", str(output), "--require-integrity"]
    assert runner.invoke(app, assemble).exit_code == 0
    assert runner.invoke(app, check).exit_code == 0
    strict = [*check, "--require-sbom-evidence"]
    assert runner.invoke(app, strict).exit_code == 1

    inventory = tmp_path / "inventory.json"
    command = [*assemble, "--sbom", str(inventory)]
    inventory.write_text('{"suite":"fixture"}', encoding="utf-8")
    assert runner.invoke(app, command).exit_code == 0
    assert runner.invoke(app, strict).exit_code == 1

    inventory.write_text(
        '{"bomFormat":"CycloneDX","specVersion":"1.7","components":[]}', encoding="utf-8"
    )
    assert runner.invoke(app, command).exit_code == 0
    assert runner.invoke(app, strict).exit_code == 0

    inventory.write_text(
        '{"bomFormat":"CycloneDX","specVersion":"1.7","components":[],"components":[]}',
        encoding="utf-8",
    )
    assert runner.invoke(app, command).exit_code == 0
    assert runner.invoke(app, strict).exit_code == 1


@pytest.mark.parametrize("bias", [False, "0.01", -0.1])
def test_invalid_bias_fails_policy_cleanly(tmp_path: Path, bias: object) -> None:
    report = tmp_path / "report.json"
    report.write_text(
        json.dumps({"sbom": "fixture.json", "metrics": {"bias_score": bias}}), encoding="utf-8"
    )
    result = runner.invoke(app, ["governance", "policy", str(report)])
    assert result.exit_code == 1
    assert "Bias score must be a number between 0 and 1" in result.output


@pytest.mark.usefixtures("configured_workspace")
@pytest.mark.parametrize(
    ("metrics", "expected"),
    [
        ({}, ["Missing evaluation exit code", "Missing evaluation bias score"]),
        ({"metrics": {"bias_score": 0.01}}, ["Missing evaluation exit code"]),
        ({"metrics": {"exit_code": 0}}, ["Missing evaluation bias score"]),
        ({"metrics": {"exit_code": 0, "bias_score": 0.01}}, []),
        ({"metrics": {"exit_code": 0, "bias_score": 0.01, "outcome": "passed"}}, []),
        (
            {"metrics": {"exit_code": 0, "bias_score": 0.01, "outcome": "failed"}},
            ["Recorded evaluation outcome must be passed"],
        ),
        (
            {"metrics": {"exit_code": 0, "bias_score": 0.01, "outcome": None}},
            ["Recorded evaluation outcome must be passed"],
        ),
    ],
)
def test_strict_release_requires_recorded_runner_and_bias_evidence(
    tmp_path: Path, metrics, expected
):
    evaluation, sbom, bundle = [
        tmp_path / name for name in ("evaluation.json", "sbom.json", "bundle.json")
    ]
    evaluation.write_text(json.dumps({"sbom": "sbom.json"} | metrics), encoding="utf-8")
    sbom.write_text(
        json.dumps(
            {
                "bomFormat": "CycloneDX",
                "specVersion": "1.7",
                "version": 1,
                "components": [{"name": "fixture", "type": "library"}],
            }
        ),
        encoding="utf-8",
    )
    assembled = runner.invoke(
        app,
        [
            "governance",
            "bundle",
            "--evaluation",
            str(evaluation),
            "--sbom",
            str(sbom),
            "--output",
            str(bundle),
        ],
    )
    assert assembled.exit_code == 0
    args = ["governance", "policy", str(bundle), "--require-integrity", "--require-sbom-evidence"]
    assert runner.invoke(app, args).exit_code == 0
    strict = runner.invoke(app, [*args, "--require-evaluation-evidence"])
    assert strict.exit_code == (1 if expected else 0)
    assert all(issue in strict.output for issue in expected)
