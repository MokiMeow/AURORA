"""Install and exercise the application wheel in a base-only virtual environment."""

import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path


def run(*args: str | Path, cwd: Path, env: dict[str, str], capture: bool = False) -> str:
    result = subprocess.run(
        [str(arg) for arg in args], cwd=cwd, env=env, check=True, text=True,
        stdout=subprocess.PIPE if capture else None,
    )
    return result.stdout if capture else ""


def check_wheel(wheel: Path, output: Path) -> None:
    output.mkdir(parents=True)
    empty, workspace = output / "empty", output / "workspace"
    empty.mkdir()
    target = output / "venv"
    env = os.environ.copy()
    for name in ("PYTHONPATH", "PYTHONHOME", "PYTHONUSERBASE"):
        env.pop(name, None)
    env.update(PIP_DISABLE_PIP_VERSION_CHECK="1", PIP_NO_INPUT="1")
    run(sys.executable, "-I", "-m", "venv", target, cwd=empty, env=env)
    binary = target / ("Scripts" if os.name == "nt" else "bin")
    python = binary / ("python.exe" if os.name == "nt" else "python")
    launch = binary / ("aurora-se.exe" if os.name == "nt" else "aurora-se")
    pip = (python, "-I", "-m", "pip")
    env["PATH"] = str(binary) + os.pathsep + env.get("PATH", "")
    run(*pip, "install", "--no-compile", wheel, cwd=empty, env=env)
    run(*pip, "check", cwd=empty, env=env)
    inventory = json.loads(run(*pip, "list", "--local", "--format=json", cwd=empty, env=env, capture=True))
    module = run(
        python, "-I", "-c", "from pathlib import Path; import aurora; print(Path(aurora.__file__).resolve())",
        cwd=empty, env=env, capture=True,
    ).strip()
    if not Path(module).is_relative_to(target):
        raise RuntimeError(f"Expected AURORA to import from the new environment: {module}")

    run(launch, "--help", cwd=empty, env=env)
    if any(empty.iterdir()):
        raise RuntimeError("Installed help created files in an empty directory")
    run(launch, "init", "--root", workspace, cwd=empty, env=env)
    defaults = (
        "configs/model.yaml", "policies/security.yaml", "prompts/planner_v1.md", "queries/python.scm",
        "scripts/eval_smoke.py", "docs/governance/ethics_charter.md", "docs/operations/SLOs.md",
    )
    missing = [name for name in defaults if not (workspace / name).is_file()]
    if missing:
        raise RuntimeError(f"Installed workspace omitted defaults: {missing}")
    result = run(
        launch, "eval", "run", "evaluation-smoke", "--config", "configs/eval.smoke.yaml",
        cwd=workspace, env=env, capture=True,
    )
    response, _ = json.JSONDecoder().raw_decode(result)
    metrics = response["metrics"]
    if (
        response["exit_code"] != 0
        or metrics.get("smoke_fixture") != 1.0
        or metrics.get("success_rate_source") != "runner_exit"
    ):
        raise RuntimeError("Installed evaluator did not produce the expected fixture receipt")
    print(result, end="")
    report = {
        "wheel": wheel.name,
        "wheel_sha256": hashlib.sha256(wheel.read_bytes()).hexdigest(),
        "python": sys.version.split()[0],
        "installed": inventory,
        "evaluation_smoke": "passed",
    }
    encoded = json.dumps(report, indent=2) + "\n"
    (output / "installed-dependencies.json").write_text(encoded, encoding="utf-8", newline="")
    print(encoded, end="")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wheel", type=Path)
    parser.add_argument("output", type=Path)
    options = parser.parse_args()
    source = options.wheel.resolve(strict=True)
    if not source.is_file() or source.suffix != ".whl":
        parser.error("wheel must be a local .whl file")
    check_wheel(source, options.output.resolve())
