# Evaluation datasets

Provision the licensed dataset and its runner before launching a SWE-bench suite. The default configuration expects these local inputs.

| Suite | Dataset directory | Runner |
| --- | --- | --- |
| `swe-bench-lite` | `datasets/swe-bench-lite` | `run.py` |
| `swe-bench-live` | `datasets/swe-bench-live` | `run_live.py` |
| `swe-bench-full` | `datasets/swe-bench-full` | `run_full.py` |

`scripts/fetch_swe_bench.sh` checks that the expected runner exists. AURORA prepares the local directory and updates its preparation metadata. The producer provisions the dataset itself, chooses the benchmark revision, and supplies the actual runner. For reproducibility, keep the exact input files and record their hashes as described in the [evaluation CLI guide](../docs/cli/evaluation.md).
