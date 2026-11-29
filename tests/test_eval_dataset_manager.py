"""Tests for dataset manager."""

import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from aurora.eval.config import DatasetManagerConfig, SuiteConfig
from aurora.eval.dataset_manager import DatasetManager


def _suite(tmp_path: Path) -> SuiteConfig:
    return SuiteConfig(
        name="lite",
        command=["python", "run.py"],
        dataset_path=tmp_path / "datasets" / "lite",
        artifacts_dir=tmp_path / "artifacts",
        schedule="nightly",
        profile="balanced",
        timeout_minutes=1,
        scenarios=None,
        baseline_metrics=None,
        compare_against=None,
        postprocessors=(),
    )


def test_dataset_manager_prepares_local_directory_and_records(tmp_path: Path):
    config = DatasetManagerConfig(
        cache_dir=tmp_path / "cache",
        manifest_path=tmp_path / "cache" / "manifest.json",
        auto_update=True,
        ttl_hours=1,
        download_base_url="https://example.com/datasets",
    )
    manager = DatasetManager(config)
    suite = _suite(tmp_path)
    manager.ensure(suite)
    manifest = json.loads(config.manifest_path.read_text(encoding="utf-8"))
    assert "lite" in manifest
    entry = manifest["lite"]
    marker = json.loads((suite.dataset_path / ".aurora_dataset").read_text(encoding="utf-8"))
    assert entry["provisioning"] == marker["provisioning"] == "external"
    assert entry["prepared_at"] == marker["prepared_at"]
    assert entry["revision_kind"] == "local_preparation_count"
    assert "last_download" not in entry and "source" not in marker
    manager.record_result(suite, "run-1", {"success_rate": 0.9})
    manifest = json.loads(config.manifest_path.read_text(encoding="utf-8"))
    assert manifest["lite"]["history"][-1]["run_id"] == "run-1"


def test_dataset_manager_respects_ttl(tmp_path: Path):
    manifest_path = tmp_path / "cache" / "manifest.json"
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(
        json.dumps(
            {
                "lite": {
                    "name": "lite",
                    "path": "datasets/lite",
                    "last_download": (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat(),
                    "revision": 1,
                    "history": [{"run_id": "prior", "metrics": {}}],
                }
            }
        ),
        encoding="utf-8",
    )
    config = DatasetManagerConfig(
        cache_dir=tmp_path / "cache",
        manifest_path=manifest_path,
        auto_update=True,
        ttl_hours=1,
        download_base_url=None,
    )
    manager = DatasetManager(config)
    suite = _suite(tmp_path)
    suite.dataset_path.mkdir(parents=True)
    (suite.dataset_path / ".aurora_dataset").touch()
    manager.ensure(suite)
    manifest = json.loads(config.manifest_path.read_text(encoding="utf-8"))
    assert manifest["lite"]["revision"] == 2
    assert "last_download" not in manifest["lite"]
    assert manifest["lite"]["history"] == [{"run_id": "prior", "metrics": {}}]


def test_parallel_writers_preserve_distinct_results(tmp_path: Path, monkeypatch):
    config = DatasetManagerConfig(tmp_path, tmp_path / "manifest.json", False, 1, None)
    suite = _suite(tmp_path)
    read_manifest = DatasetManager._load_manifest

    def delayed_read(path: Path):
        data = read_manifest(path)
        time.sleep(0.01)
        return data

    monkeypatch.setattr(DatasetManager, "_load_manifest", staticmethod(delayed_read))

    def write(index: int):
        DatasetManager(config).record_result(suite, f"run-{index}", {"case_count": index})

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(write, range(16)))
    manifest = read_manifest(config.manifest_path)
    assert {entry["run_id"] for entry in manifest["lite"]["history"]} == {
        f"run-{i}" for i in range(16)
    }

    before = config.manifest_path.read_bytes()
    write(0)
    assert config.manifest_path.read_bytes() == before
    with pytest.raises(ValueError, match="different metrics"):
        DatasetManager(config).record_result(suite, "run-0", {"case_count": 99})
    assert config.manifest_path.read_bytes() == before


def test_malformed_manifest_is_preserved(tmp_path: Path):
    config = DatasetManagerConfig(tmp_path, tmp_path / "manifest.json", False, 1, None)
    config.manifest_path.write_bytes(b"{a broken file")
    with pytest.raises(ValueError):
        DatasetManager(config).ensure(_suite(tmp_path))
    assert config.manifest_path.read_bytes() == b"{a broken file"
