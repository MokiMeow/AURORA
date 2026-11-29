"""Dataset management utilities for evaluation suites."""

from __future__ import annotations

import json
import logging
import os
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

from .config import DatasetManagerConfig, SuiteConfig

LOGGER = logging.getLogger(__name__)


@dataclass(slots=True)
class DatasetManager:
    config: DatasetManagerConfig

    def ensure(self, suite: SuiteConfig) -> None:
        """Ensure the dataset for the suite is available and up to date."""
        with self._manifest_lock() as path:
            manifest = self._load_manifest(path)
            entry = manifest.setdefault(suite.name, {})
            dataset_path = suite.dataset_path
            dataset_path.mkdir(parents=True, exist_ok=True)
            if self._needs_refresh(entry):
                self._download_dataset(suite, dataset_path)
                entry.update(
                    name=suite.name,
                    path=str(dataset_path),
                    last_download=datetime.now(timezone.utc).isoformat(),
                    revision=entry.get("revision", 0) + 1,
                )
                self._write_json(path, manifest)

    def record_result(self, suite: SuiteConfig, run_id: str, metrics: dict[str, Any]) -> None:
        with self._manifest_lock() as path:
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
        last_download = entry.get("last_download")
        if not last_download:
            return True
        try:
            last_dt = datetime.fromisoformat(last_download)
        except (TypeError, ValueError):
            return True
        if last_dt.tzinfo is None:
            last_dt = last_dt.replace(tzinfo=timezone.utc)
        expiry = last_dt + timedelta(hours=self.config.ttl_hours)
        return datetime.now(timezone.utc) > expiry

    def _download_dataset(self, suite: SuiteConfig, dataset_path: Path) -> None:
        dataset_path.mkdir(parents=True, exist_ok=True)
        marker = dataset_path / ".aurora_dataset"
        content = {
            "suite": suite.name,
            "downloaded_at": datetime.now(timezone.utc).isoformat(),
            "source": self.config.download_base_url,
        }
        self._write_json(marker, content)
        LOGGER.info("Prepared dataset %s at %s", suite.name, dataset_path)

    @contextmanager
    def _manifest_lock(self) -> Iterator[Path]:
        path = self.config.manifest_path.resolve()
        path.parent.mkdir(parents=True, exist_ok=True)
        # SQLite releases its process lock automatically if a writer exits.
        lock = path.with_name(path.name + ".lock.sqlite3")
        with closing(sqlite3.connect(lock, timeout=10, isolation_level=None)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            yield path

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
        temporary_path = None
        try:
            with NamedTemporaryFile(dir=path.parent, delete=False) as temporary:
                temporary_path = Path(temporary.name)
                temporary.write(json.dumps(payload, indent=2, allow_nan=False).encode("utf-8"))
                temporary.flush()
                os.fsync(temporary.fileno())
            temporary_path.replace(path)
        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)
