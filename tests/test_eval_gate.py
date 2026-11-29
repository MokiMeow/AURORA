"""SWE-bench regression gate acceptance tests."""

import json
from math import comb, log10
from pathlib import Path

import pytest
from typer.testing import CliRunner

from aurora.eval.gate import _exact_p_value
from cli.main import app

runner = CliRunner()


def report(path: Path, resolved: list[str], unresolved: list[str], **extra: object) -> None:
    payload = {
        "total_instances": len(resolved) + len(unresolved),
        "resolved_ids": resolved,
        "unresolved_ids": unresolved,
    }
    path.write_text(json.dumps(payload | extra), encoding="utf-8")


def test_regression_blocks_a_candidate_that_resolves_more(tmp_path: Path) -> None:
    baseline, candidate = tmp_path / "base.json", tmp_path / "candidate.json"
    report(baseline, ["keep", "lost"], ["still-fails", "gain-b", "gain-a"])
    report(candidate, ["gain-b", "keep", "gain-a"], ["lost", "still-fails"])
    args = ["eval", "gate", str(baseline), str(candidate)]
    blocked = runner.invoke(app, args)
    assert blocked.exit_code == 1
    assert json.loads(blocked.stdout) == {
        "status": "fail",
        "case_count": 5,
        "baseline_resolved": 2,
        "candidate_resolved": 3,
        "both_resolved": 1,
        "both_unresolved": 1,
        "improved_ids": ["gain-a", "gain-b"],
        "regressed_ids": ["lost"],
        "max_regressions": 0,
        "mcnemar_exact_p_value": 1.0,
        "mcnemar_log10_p_value": 0.0,
        "comparability": {"mode": "legacy_unpinned"},
    }
    allowed = runner.invoke(app, [*args, "--max-regressions", "1"])
    assert allowed.exit_code == 0
    assert json.loads(allowed.stdout)["status"] == "pass"


@pytest.mark.parametrize(
    ("improvements", "regressions", "p_value"), [(6, 0, 0.03125), (7, 2, 0.1796875)]
)
def test_exact_probability(
    tmp_path: Path, improvements: int, regressions: int, p_value: float
) -> None:
    baseline, candidate = tmp_path / "base.json", tmp_path / "candidate.json"
    improved = [f"improved-{i}" for i in range(improvements)]
    regressed = [f"regressed-{i}" for i in range(regressions)]
    report(baseline, regressed, improved)
    report(candidate, improved, regressed)
    result = runner.invoke(
        app, ["eval", "gate", str(baseline), str(candidate), "--max-regressions", str(regressions)]
    )
    assert result.exit_code == 0
    assert json.loads(result.stdout)["mcnemar_exact_p_value"] == p_value


def test_probability_matches_independent_binomial_sum() -> None:
    for improved in range(40):
        for regressed in range(40):
            total = improved + regressed
            expected = min(
                1.0, 2 * sum(comb(total, i) for i in range(min(improved, regressed) + 1)) / 2**total
            )
            probability, exponent = _exact_p_value(improved, regressed)
            assert probability == expected
            assert exponent == pytest.approx(log10(expected), abs=1e-12)


def test_gate_preserves_log_probability_below_float_precision(tmp_path: Path) -> None:
    baseline, candidate = tmp_path / "base.json", tmp_path / "candidate.json"
    ids = [str(i) for i in range(1500)]
    report(baseline, [], ids)
    report(candidate, ids, [])
    result = runner.invoke(app, ["eval", "gate", str(baseline), str(candidate)])
    assert result.exit_code == 0
    output = json.loads(result.stdout)
    assert output["mcnemar_exact_p_value"] == 0.0
    assert output["mcnemar_log10_p_value"] == pytest.approx(-1499 * log10(2))


@pytest.mark.parametrize(
    ("resolved", "unresolved", "extra", "reason"),
    [
        (["different"], [], {}, "cohorts differ"),
        ([], [], {"total_instances": 1}, "cover the nonempty declared dataset"),
        (["case"], [], {"error_ids": ["case"]}, "ungraded instances"),
        (["case"], [], {"error_instances": 1}, "Declared count error_instances"),
        ([], ["case"], {"infra_failure_ids": ["case"]}, "infrastructure or ambiguous failures"),
        ([], ["case"], {"failure_reasons": {"case": "report unavailable"}}, "failure reasons"),
        (["case"], [], {"completed_ids": [], "completed_instances": 0}, "completed_ids"),
        (["case"], [], {"completed_ids": ["case", "other"]}, "completed_ids"),
        (["case"], [], {"completed_instances": 0}, "completed_instances"),
        (["case"], [], {"submitted_ids": ["other"]}, "submitted_ids"),
        (["case"], [], {"submitted_ids": ["case"], "submitted_instances": 2}, "submitted_instances"),
        (["case", "case"], [], {}, "Duplicate instance IDs"),
        (["case"], ["case"], {}, "both resolved and unresolved"),
    ],
)
def test_invalid_pairs(tmp_path: Path, resolved, unresolved, extra, reason) -> None:
    baseline, candidate = tmp_path / "base.json", tmp_path / "candidate.json"
    report(baseline, ["case"], [])
    report(candidate, resolved, unresolved, **extra)
    result = runner.invoke(app, ["eval", "gate", str(baseline), str(candidate)])
    assert result.exit_code == 2
    output = json.loads(result.stdout)
    assert output["status"] == "invalid"
    assert reason in output["reason"]
    assert "mcnemar_exact_p_value" not in output
    if reason == "cohorts differ":
        assert output["baseline_only_ids"] == ["case"]
        assert output["candidate_only_ids"] == ["different"]


def test_accepts_current_harness_coverage_and_extra_submissions(tmp_path: Path) -> None:
    baseline, candidate = tmp_path / "base.json", tmp_path / "candidate.json"
    result_fields = {
        "schema_version": 2,
        "completed_ids": ["case"],
        "completed_instances": 1,
        "submitted_ids": ["case", "outside-dataset"],
        "submitted_instances": 2,
        "failure_reasons": {},
    }
    report(baseline, [], ["case"], **result_fields)
    report(candidate, ["case"], [], **result_fields)
    result = runner.invoke(app, ["eval", "gate", str(baseline), str(candidate)])
    assert result.exit_code == 0
    summary = json.loads(result.stdout)
    assert summary["case_count"] == 1
    assert summary["improved_ids"] == ["case"]


def _pin(summary: Path, dataset: Path, grader: Path, output: Path) -> dict:
    result = runner.invoke(
        app, ["eval", "pin", str(summary), "--dataset", str(dataset), "--grader", str(grader)]
    )
    assert result.exit_code == 0
    output.write_text(result.stdout, encoding="utf-8")
    return json.loads(result.stdout)


def test_strict_gate_requires_two_comparable_pins(tmp_path: Path) -> None:
    baseline, candidate = tmp_path / "baseline.json", tmp_path / "candidate.json"
    dataset, grader = tmp_path / "dataset.json", tmp_path / "grader.lock"
    baseline_pin, candidate_pin = tmp_path / "baseline.pin.json", tmp_path / "candidate.pin.json"
    report(baseline, [], ["case"])
    report(candidate, ["case"], [])
    dataset.write_bytes(b'{"snapshot":"first"}')
    grader.write_bytes(b"grader-version=one")
    pinned = _pin(baseline, dataset, grader, baseline_pin)
    _pin(candidate, dataset, grader, candidate_pin)
    args = ["eval", "gate", str(baseline), str(candidate)]
    pin_args = ["--baseline-pin", str(baseline_pin), "--candidate-pin", str(candidate_pin)]

    for options in (["--require-pins"], pin_args[:2]):
        result = runner.invoke(app, [*args, *options])
        assert result.exit_code == 2
        assert "Both baseline and candidate pins are required" in result.stdout

    valid = runner.invoke(app, [*args, *pin_args, "--require-pins"])
    assert valid.exit_code == 0
    assert json.loads(valid.stdout)["comparability"] == {
        "mode": "matching_pins",
        "dataset_sha256": pinned["dataset_sha256"],
        "grader_sha256": pinned["grader_sha256"],
    }

    original = candidate.read_bytes()
    candidate.write_bytes(original + b"\n")
    stale = runner.invoke(app, [*args, *pin_args])
    assert stale.exit_code == 2
    assert "does not match the run summary bytes" in stale.stdout
    candidate.write_bytes(original)

    for artifact, label in ((dataset, "dataset snapshot"), (grader, "grader file")):
        original = artifact.read_bytes()
        artifact.write_bytes(b"changed")
        _pin(candidate, dataset, grader, candidate_pin)
        different = runner.invoke(app, [*args, *pin_args])
        assert different.exit_code == 2
        assert f"Pinned {label} differs" in different.stdout
        artifact.write_bytes(original)
