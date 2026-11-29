"""Tests for governance CLI."""

import hashlib
import json
from pathlib import Path

from typer.testing import CliRunner

from aurora.governance.integrity import build_manifest
from cli.main import app

runner = CliRunner()


def test_governance_bundle_and_policy(tmp_path: Path) -> None:
    evaluation = tmp_path / "evaluation.json"
    evaluation.write_text(
        json.dumps(
            {
                "evaluation": {"suite": "lite", "metrics": {"bias_score": 0.01}, "sbom": "sbom.json"},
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


def test_governance_compliance() -> None:
    result = runner.invoke(app, ["governance", "compliance"])
    assert result.exit_code == 0
    data = json.loads(result.stdout)
    assert data["framework"].startswith("SOC2")
    assert "summary" in data
