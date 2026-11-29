# Evaluation commands

`aurora-se eval run SUITE` runs the configured suite. `aurora-se eval compare RUN_A RUN_B` compares aggregate AURORA metric files. `aurora-se eval report` lists saved runs.

## Gate a SWE-bench candidate

```powershell
aurora-se eval gate logs/evaluation/baseline/results.json logs/evaluation/candidate/results.json
```

The gate reads the two SWE-bench run summaries offline. Both reports must grade every declared instance and contain identical instance IDs. Missing predictions, empty patches, errors, duplicate IDs, and flagged infrastructure or ambiguous failures invalidate the comparison. If the cohorts differ, the JSON lists the IDs unique to each cohort. Use reports from the same benchmark revision and scoring configuration. The summaries do not establish those properties by themselves. [SWE-bench result fields](https://www.swebench.com/SWE-bench/guides/evaluation/#understanding-evaluation-results)

The JSON output lists which instances improved or regressed, counts stable outcomes, and reports an exact two-sided McNemar p-value for the discordant pairs. The p-value describes statistical evidence under the independent-pairs assumption. The release verdict uses the explicit case budget, which defaults to zero regressions. Set `--max-regressions N` if your release policy permits a larger budget. Improvements never cancel a regression. [NIST McNemar test](https://www.itl.nist.gov/div898/software/dataplot/refman1/auxillar/mcnemar.htm)

| Exit code | Meaning |
| --- | --- |
| `0` | Valid comparison within the regression budget |
| `1` | Valid comparison exceeded the regression budget |
| `2` | Inputs could not be compared |

Run `python -m pytest tests/test_eval_gate.py` for examples including an improved overall score with one case regression and two reports with different instance IDs.
