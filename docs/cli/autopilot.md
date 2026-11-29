# Autopilot Command

`aurora-se autopilot --task TASK` writes local session artifacts for plan, apply and reward simulation. Actual planning and application are scaffolded. With `--no-dry-run`, the evaluation step runs the first configured suite and reports the real runner outcome.

- `--max-iterations` stops at the configured phase limit.
- `--max-cost` stops when the token-cost estimate exceeds the budget.
- `--seed` makes the estimates reproducible.
- `--plugin` loads extension hooks.
- `--dry-run` records `evaluation_outcome: skipped` in the session. Skipped evaluations do not add a metrics row.
- `--require-confirm` prompts before the apply phase.

If the evaluation runs, the command reports its exit code and keeps its metrics and governance receipt. A runner failure or timeout exits nonzero after reporting those artifacts. Older dry-run metrics remain readable on disk and are excluded from analytics. [Process exit codes](https://docs.github.com/en/actions/how-tos/create-and-publish-actions/set-exit-codes)

