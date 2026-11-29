"""Evaluation configuration models."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional, Tuple

DEFAULT_LOG_CAPTURE_BYTES = 1024 * 1024
MAX_LOG_CAPTURE_BYTES = 16 * DEFAULT_LOG_CAPTURE_BYTES


@dataclass(slots=True)
class SuiteConfig:
    name: str
    command: list[str]
    dataset_path: Path
    artifacts_dir: Path
    schedule: str
    profile: str
    timeout_minutes: int
    scenarios: Optional[int]
    baseline_metrics: Optional[Path]
    compare_against: Optional[str]
    postprocessors: Tuple[str, ...]
    sbom_source: Path | None = None
    log_capture_bytes: int = DEFAULT_LOG_CAPTURE_BYTES

    def __post_init__(self) -> None:
        if (
            type(self.log_capture_bytes) is not int
            or not 1 <= self.log_capture_bytes <= MAX_LOG_CAPTURE_BYTES
        ):
            raise ValueError(f"log_capture_bytes must be an integer from 1 to {MAX_LOG_CAPTURE_BYTES}")


@dataclass(slots=True)
class DatasetManagerConfig:
    cache_dir: Path
    manifest_path: Path
    auto_update: bool
    ttl_hours: int
    download_base_url: Optional[str]


@dataclass(slots=True)
class AnalyticsConfig:
    metrics_csv: Path
    dashboard_html: Path
    compare_dir: Path


@dataclass(slots=True)
class EvaluationConfig:
    suites: Dict[str, SuiteConfig]
    results_dir: Path
    dataset_manager: DatasetManagerConfig
    analytics: AnalyticsConfig
    governance_bundle_dir: Path = Path("docs/governance/bundles")

