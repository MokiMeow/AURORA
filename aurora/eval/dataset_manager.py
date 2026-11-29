"""Dataset management utilities for evaluation suites."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from aurora.files import artifact_lock, write_atomic

from .config import DatasetManagerConfig, SuiteConfig

LOGGER = logging.getLogger(__name__)


@dataclass(slots=True)
class DatasetManager:
    config: DatasetManagerConfig

    def ensure(self, suite: SuiteConfig) -> None:
        """Prepare a working directory for evaluation inputs provisioned externally."""
        with artifact_lock(self.config.manifest_path) as path:
            manifest = self._load_manifest(path)
            entry = manifest.setdefault(suite.name, {})
            dataset_path = suite.dataset_path
            dataset_path.mkdir(parents=True, exist_ok=True)
            marker = dataset_path / ".aurora_dataset"
            if not marker.is_file() or self._needs_refresh(entry):
                prepared_at = datetime.now(timezone.utc).isoformat()
                self._prepare_dataset(suite, marker, prepared_at)
                entry.update(
                    name=suite.name,
                    path=str(dataset_path),
                    prepared_at=prepared_at,
                    provisioning="external",
                    revision=entry.get("revision", 0) + 1,
                    revision_kind="local_preparation_count",
                )
                entry.pop("last_download", None)
                self._write_json(path, manifest)

    def record_result(self, suite: SuiteConfig, run_id: str, metrics: dict[str, Any]) -> None:
        with artifact_lock(self.config.manifest_path) as path:
            manifest = self._load_manifest(path)
            entry = manifest.setdefault(suite.name, {})
            history = entry.setdefault("history", [])
            if not isinstance(history, list) or any(not isinstance(run, dict) for run in history):
                raise ValueError("Invalid evaluation history in dataset manifest")
            for prior in history:
                if prior.get("run_id") == run_id:
                    if prior.get("metrics") != metrics:
                        raise ValueError("Run ID already has different metrics")
                    return
            history.append(
                {
                    "run_id": run_id,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "metrics": metrics,
                }
            )
            entry["history"] = history[-20:]
            self._write_json(path, manifest)

    def _needs_refresh(self, entry: dict[str, Any]) -> bool:
        if not entry:
            return True
        if not self.config.auto_update:
            return False
        last_prepared = entry.get("prepared_at", entry.get("last_download"))
        if not last_prepared:
            return True
        try:
            last_dt = datetime.fromisoformat(last_prepared)
        except (TypeError, ValueError):
            return True
        if last_dt.tzinfo is None:
            last_dt = last_dt.replace(tzinfo=timezone.utc)
        expiry = last_dt + timedelta(hours=self.config.ttl_hours)
        return datetime.now(timezone.utc) > expiry

    def _prepare_dataset(self, suite: SuiteConfig, marker: Path, prepared_at: str) -> None:
        content = {
            "suite": suite.name,
            "prepared_at": prepared_at,
            "provisioning": "external",
        }
        self._write_json(marker, content)
        LOGGER.info("Prepared evaluation directory for externally provisioned suite %s", suite.name)

    @staticmethod
    def _load_manifest(path: Path) -> dict[str, Any]:
        try:
            manifest = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        if not isinstance(manifest, dict) or any(
            not isinstance(entry, dict) for entry in manifest.values()
        ):
            raise ValueError("Expected a dataset manifest object with suite entries")
        return manifest

    @staticmethod
    def _write_json(path: Path, payload: dict[str, Any]) -> None:
        write_atomic(path, json.dumps(payload, indent=2, allow_nan=False).encode("utf-8"))
