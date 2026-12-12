# Evaluation commands

`aurora-se eval run SUITE` runs the configured suite. `aurora-se eval compare RUN_A RUN_B` compares aggregate AURORA metric files. `aurora-se eval report` lists saved runs.

The CPython 3.12 CI wheel smoke installs the built wheel and its base dependencies in a fresh virtual environment. It checks the packaged workspace defaults and runs the synthetic evaluation fixture through the installed command. The output directory contains `installed-dependencies.json` with the wheel SHA-256 and exact Python package versions. Lint, pytest and the dependency audit run in the development environment.

`eval run` publishes raw output and metrics for runner failures, timeouts, and launch errors. It exits nonzero after writing the artifacts, preserving normal runner exit codes and using `124` for a timeout or `127` when the command could not start. The output records the outcome even if the runner wrote partial metrics. The governance policy rejects reports that record an unsuccessful evaluation. [Python subprocess timeouts](https://docs.python.org/3/library/subprocess.html#subprocess.TimeoutExpired)

The timeout applies to the configured runner process. AURORA collects the stdout and stderr already written when the runner exits or times out. Helpers can retain output handles after a runner exits. Configure the runner to wait for or clean up its own helpers as needed. [CPython inherited output handles](https://bugs.python.org/issue37424)

The raw receipt retains the first 1 MiB of each stream by default. Set `log_capture_bytes` in YAML defaults or in a suite to change the per-stream limit, up to 16 MiB. `stdout_omitted_bytes` and `stderr_omitted_bytes` count bytes omitted from the snapshot before text decoding. When stdout is incomplete, the rate source is `truncated_stdout`, the process exit is recorded, and governance rejects the run as measurement evidence. Stderr truncation is diagnostic and leaves complete stdout measurements usable. The capture limit bounds memory and saved output. The temporary files can still grow on disk while the runner writes to them. [Python subprocess output buffering](https://docs.python.org/3/library/subprocess.html#subprocess.Popen.communicate)

The JSON dataset manifest retains up to 20 results per suite across dataset refreshes. Processes sharing it coordinate writes through an adjacent `.lock.sqlite3` file and replace the JSON atomically. Replaying a recent run ID with the same metrics leaves the history intact. A conflicting replay or unreadable manifest fails without rewriting the file. Keep the lock file in place while evaluations are active. [SQLite write transactions](https://www.sqlite.org/lang_transaction.html)

Datasets are provisioned externally. The manifest's `prepared_at` and `revision` describe local preparation. They carry no benchmark version or download claim. Older `last_download` timestamps remain readable for refresh scheduling. The legacy `download_base_url` setting does not trigger downloads. Record the true snapshot identity through the pin workflow below. [Hugging Face dataset revisions](https://huggingface.co/docs/datasets/loading)

## Inspect run history offline

Open the generated HTML in a browser. Select a suite to see its success
trend. Missing scores break the line, and multiple suites show separate
points. The blue bars use the latency scale on the right. The horizontal
axis numbers the filtered rows in run ID order. Duplicate IDs remain
separate observations.

Use the slider or arrow keys to read one run at a time. Press Enter on
the slider to focus its table row. Choose **Pin baseline** and move the
slider to another run from the same named suite. The dashboard subtracts
the baseline from the selected run. A rise from 58% to 94% shows +36
percentage points. Negative latency means the selected run was faster.
Each difference needs both measurements. Suite names alone cannot verify
that the same cases ran. Use `eval gate` to check SWE-bench cohorts.

The pin stays on the same row across filters, even with duplicate IDs.
**Unpin**, **Reset** or reloading the page clears it.
**Save chart** exports a standalone SVG
of the filtered measurements with a legend. It omits run IDs, failure
text, the baseline marker and the selection cursor. The HTML itself includes the full table,
even when filters hide some rows. Without JavaScript the table remains
available and the interactive controls stay hidden.

## Metric sources and publication

Evaluation artifacts are published one complete file at a time. The CSV and dashboard can still be rebuilt from valid run metrics if an older metrics file is damaged. Analytics logs skipped files and leaves unknown measurements blank. A failed export preserves any prior CSV or dashboard file. [Atomic file replacement](https://docs.python.org/3/library/os.html#os.replace)

`success_rate_source` distinguishes a valid rate reported by a successful runner (`reported`), a rate from a failed run (`partial_report`), and the compatibility value derived from its exit status (`runner_exit`). The CSV, dashboard and `eval report` expose `reported_success_rate` only for the first case. A successful process with no reported rate leaves this measurement blank. Historical metrics missing the source field are marked `legacy_unclassified`. `eval compare` calculates a rate delta for labeled reports only when both explicitly reported valid rates. Comparisons of two legacy files retain their original numeric behavior. The built-in smoke fixture checks the pipeline and supplies no benchmark rate. These rates come from the runner. Use `eval gate` to check case coverage and cohort identity for SWE-bench. [SWE-bench run versus grading outcomes](https://www.swebench.com/SWE-bench/guides/evaluation/#why-ran-successfully-can-disagree-with-the-error-count)

The runner can declare `success_rate` and `bias_score` using `METRIC: name=value` or the uppercase `NAME=value` form. Both are finite numbers between 0 and 1. Repeated declarations of the same numeric value are accepted. A malformed declaration or different values for one measurement are recorded in `runner_measurement_issues` and rejected by governance. An affected bias score is omitted. When the success rate is affected, reports leave `reported_success_rate` blank and the stored `success_rate` uses the compatibility value labeled `runner_exit`. The command preserves the runner exit code. Older results without the issue field remain readable. [OpenTelemetry handling of conflicting metric declarations](https://opentelemetry.io/docs/specs/otel/metrics/data-model/#opentelemetry-protocol-data-model-consumer-recommendations)

On Windows, a reader can briefly prevent replacement while it keeps the prior file open. AURORA retries short sharing conflicts for up to 60 milliseconds of delay. If the lock persists, a required artifact reports the write failure and the prior file is preserved. [Windows file sharing](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-createfilew)

Every run writes a `*_governance.json` receipt beside its raw and compliance artifacts. The `eval run` response includes the receipt path and its exact SHA-256. Retain the run-specific file and digest for release verification. The suite's `*_latest.json` can advance when another run completes. A failed latest-alias update leaves the run receipt available. [SLSA guidance on distributing provenance](https://slsa.dev/spec/v1.2/distributing-provenance)

The raw and compliance receipts and the completion event identify the producing `aurora-se` package and its version. The identity fields label the suite runner as a configured subprocess without storing its command or arguments. Planner and executor versions are `unknown` in new completion events. The package version is a release label. Record the runner's build and exact input digests separately when producing benchmark evidence. [Python package metadata](https://packaging.python.org/en/latest/specifications/core-metadata/)

Set `sbom_source` in a suite's YAML config to a CycloneDX JSON file produced for the evaluated environment. A relative path is resolved from the suite's `dataset` directory. AURORA checks the document header and component entries, preserves the supplied bytes in the run artifacts, and embeds the document in the checksummed governance bundle. The compliance report records missing, invalid, or unconfigured evidence explicitly. This check establishes the document's basic shape. Use your producer's schema validation and provenance controls to establish its accuracy. [CycloneDX JSON reference](https://cyclonedx.org/docs/1.6/json/)

## Gate a SWE-bench candidate

```powershell
aurora-se eval gate logs/evaluation/baseline/results.json logs/evaluation/candidate/results.json
```

The gate reads the two SWE-bench run summaries offline. Both reports must grade every declared instance and contain identical instance IDs. Missing predictions, empty patches, errors, duplicate IDs, and flagged infrastructure or ambiguous failures invalidate the comparison. If the cohorts differ, the JSON lists the IDs unique to each cohort. A valid comparison with neither pin reports `comparability.mode: legacy_unpinned`. [SWE-bench result fields](https://www.swebench.com/SWE-bench/guides/evaluation/#understanding-evaluation-results)

When present, completion fields must match the graded instances and submission fields must cover them. Predictions for instances outside the evaluated dataset may appear in the submission fields and are excluded from the comparison. The gate also rejects a nonempty `failure_reasons` map. Older reports may omit these additional fields. [SWE-bench report producer](https://github.com/SWE-bench/SWE-bench/blob/main/swebench/harness/reporting.py)

The JSON output lists which instances improved or regressed, counts stable outcomes, and reports an exact two-sided McNemar p-value for the discordant pairs. The p-value describes statistical evidence under the independent-pairs assumption. The release verdict uses the explicit case budget, which defaults to zero regressions. Set `--max-regressions N` if your release policy permits a larger budget. Improvements never cancel a regression. [NIST McNemar test](https://www.itl.nist.gov/div898/software/dataplot/refman1/auxillar/mcnemar.htm)

`mcnemar_log10_p_value` preserves the probability's base-10 logarithm when a very small p-value rounds to zero in `mcnemar_exact_p_value`.

| Exit code | Meaning |
| --- | --- |
| `0` | Valid comparison within the regression budget |
| `1` | Valid comparison exceeded the regression budget |
| `2` | Inputs could not be compared |

Run `python -m pytest tests/test_eval_gate.py` for examples including an improved overall score with one case regression and two reports with different instance IDs.

## Require matching benchmark inputs in CI

The SWE-bench runners are provisioned separately from AURORA. Have the trusted producing job record the exact dataset snapshot file passed to the harness and a grader lock file covering the harness commit, relevant grader flags, and immutable image digests where applicable. Generate each sidecar from that run's actual inputs and preserve it with the run summary in the CI artifact store. [SWE-bench harness options](https://github.com/SWE-bench/SWE-bench/blob/main/swebench/harness/run_evaluation.py), [Dataset revisions](https://huggingface.co/docs/datasets/loading), [Image digests](https://docs.docker.com/dhi/explore/security-concepts/digests/)

```powershell
aurora-se eval pin baseline/results.json --dataset baseline/dataset.jsonl --grader baseline/grader.lock |
    Set-Content -Encoding Ascii baseline/results.pin.json
aurora-se eval pin candidate/results.json --dataset candidate/dataset.jsonl --grader candidate/grader.lock |
    Set-Content -Encoding Ascii candidate/results.pin.json
aurora-se eval gate baseline/results.json candidate/results.json --require-pins `
    --baseline-pin baseline/results.pin.json --candidate-pin candidate/results.pin.json `
    --dataset /trusted/dataset.jsonl
```

The SHA-256 sidecar binds the exact summary bytes to the hashes of the two supplied files. The gate rejects a single pin, a stale summary digest, or differing dataset or grader hashes. Matching pins report `comparability.mode: matching_pins`. Pins are unsigned and can be regenerated. They record the producer's choice of input files, so their value depends on the producer, the completeness of the grader lock, and the integrity of the artifact store.

Use `--dataset` with an independently retained copy of the exact local JSON or JSONL file passed to both runs. The gate checks every `instance_id` against both graded cohorts and lists missing and extra IDs per run. When pins are supplied, the file bytes must also match their dataset SHA-256. A successful comparison includes `dataset_cohort_verified: true`. If a run intentionally used a subset, use that subset file as the input to both runs and to the gate. Use JSONL to read large snapshots one row at a time. [SWE-bench local dataset loader](https://github.com/SWE-bench/SWE-bench/blob/main/swebench/harness/utils.py)

## Optional browser check

With Python Playwright and Chromium installed in your development environment,
run `python -m tests.check_dashboard_browser` from the checkout. To use a
system browser, append `--chromium /path/to/chromium`. This is a standalone
developer check. Report generation needs neither Playwright nor a browser.

The check creates disposable metrics, loads the HTML offline at four widths
and exercises filtering, score gaps, duplicate IDs, baseline comparisons,
keyboard navigation, chart export and a separate JavaScript-disabled view.
