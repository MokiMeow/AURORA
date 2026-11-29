"""SWE-bench regression gate acceptance tests."""

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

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


@pytest.mark.parametrize(
    ("resolved", "unresolved", "extra", "reason"),
    [
        (["different"], [], {}, "cohorts differ"),
        ([], [], {"total_instances": 1}, "cover the nonempty declared dataset"),
        (["case"], [], {"error_ids": ["case"]}, "ungraded instances"),
        (["case"], [], {"error_instances": 1}, "Declared count error_instances"),
        ([], ["case"], {"infra_failure_ids": ["case"]}, "infrastructure or ambiguous failures"),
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
