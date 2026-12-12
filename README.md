# AURORA-SE

Autonomous Unified Repo Orchestrator for Reasoning & Adaptation — Self-Editing.

## Overview

AURORA-SE is a self-adapting engineering system that plans, applies, verifies, and learns from code changes across large-scale monorepos. It orchestrates a PDCA loop backed by observability, governance, and compliance controls.

### Tech Stack Highlights

- Planner: DeepSeek-R1 via Ollama with optional GPT-4o-mini/Gemini critic stack
- Repo Intelligence: tree-sitter, pgvector, optional Milvus, Neo4j adapter
- Execution: Docker/Firecracker sandbox, CI profiles (fast/balanced/thorough)
- Observability: OpenTelemetry, Prometheus, Grafana dashboards
- Dependency evidence: CycloneDX, pip-audit, pip-licenses, and the policy engine
- Learning: Filtered-SFT with LoRA/PEFT adapters, federated sync
- Evaluation: deterministic CI smoke coverage plus manually provisioned SWE-Bench suites

### Getting Started

Use Python 3.10–3.12 and create a virtual environment. For development from a
source checkout, install the project and development tools in editable mode:

```shell
python -m pip install -e '.[dev]'
aurora-se init
python -m ruff check .
python -m mypy aurora cli
python -m pytest
```

For use from a built wheel, install the wheel and initialize a workspace at the
directory where you want to run AURORA-SE:

```shell
python -m pip install aurora_se-0.1.0-py3-none-any.whl
aurora-se init --root /path/to/workspace
```

Initialization creates the runtime directories and copies the bundled default
configurations, policies, prompts, queries, automation scripts, ethics charter,
and SLO summary. Re-run `init` to add defaults missing from older workspaces.
Existing workspace files are preserved. `pyproject.toml` is the supported
dependency source until the project adopts a universal lock file.

Optionally install Git hooks with `pre-commit install` and start local services
with `docker compose up -d`. See `docs/quickstart.md` for the full local workflow.

SWE-Bench workflows are manual by design. Before dispatching one, place the corresponding licensed dataset and runner under `datasets/swe-bench-*`; the workflow validates those inputs and fails clearly when they are absent.

### See what changed between evaluations

Run `python -m cli.main eval compare baseline.json candidate.json --changes-only`
to hide unchanged fields. Each row labels an addition, removal or change,
even when a value is null. A null delta means no numeric difference could be
computed reliably. Boolean flags are categorical and integer counts retain
full precision. Malformed reports exit with status 2.

### Review evaluation runs offline

Run `python -m cli.main eval report --config configs/eval.yaml` and open
the printed dashboard path. A self-contained SVG chart works offline.
Filter by suite, search run IDs or failure reasons and select a bar or
point to inspect its row. Use the run slider with arrow keys, then press
Enter to jump to the table. Choose **Pin baseline** and move the slider
to see how success rate and latency changed against that run within the
same suite. **Save chart** exports the current selection
as SVG. The table is readable without JavaScript. The report contains
all available suites even when you use `--suite` to narrow the terminal summary.

The success rate describes a benchmark measurement. A successful process
exit alone leaves the rate blank. The median uses available nonnegative
latencies in the current selection. Runs are ordered by ID, and a trend
line appears when the selection contains a single suite.
