"""SHA-256 integrity checks for exported governance bundles."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

MANIFEST_KEY = "integrity"
MANIFEST_VERSION = 1
EVALUATION_ARTIFACTS_KEY = "evaluation_artifacts"
EVALUATION_ARTIFACTS_VERSION = 1
REQUIRED_ARTIFACT_ROLES = frozenset({"raw", "metrics", "compliance", "telemetry"})
ARTIFACT_ROLES = REQUIRED_ARTIFACT_ROLES | {"sbom"}
REQUIRED_SECTIONS = frozenset(
    {"evaluation", "policy_overrides", "ethics_charter", "slo_summary", "swe_bench_trends"}
)


def _section_digest(value: Any) -> str:
    data = json.dumps(
        value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    return hashlib.sha256(data.encode("ascii")).hexdigest()


def build_manifest(sections: dict[str, Any]) -> dict[str, Any]:
    """Record a digest for every section before adding the manifest itself."""
    return {
        "version": MANIFEST_VERSION,
        "algorithm": "sha256",
        "sections": {name: _section_digest(value) for name, value in sorted(sections.items())},
    }


def verify_manifest(payload: dict[str, Any]) -> list[str]:
    """Check section coverage and digests using the declared manifest version."""
    if MANIFEST_KEY not in payload:
        return ["Missing integrity manifest"]
    manifest = payload[MANIFEST_KEY]
    if not isinstance(manifest, dict) or manifest.keys() != {"version", "algorithm", "sections"}:
        return ["Malformed integrity manifest"]
    version = manifest["version"]
    if type(version) is not int or version != MANIFEST_VERSION or manifest["algorithm"] != "sha256":
        return ["Unsupported integrity manifest version or algorithm"]
    digests = manifest["sections"]
    if not isinstance(digests, dict):
        return ["Malformed integrity manifest sections"]

    sections = {name: value for name, value in payload.items() if name != MANIFEST_KEY}
    issues = [
        f"Missing bundle section {name!a}" for name in sorted(REQUIRED_SECTIONS - sections.keys())
    ]
    issues.extend(
        f"Unexpected digest for section {name!a}" for name in sorted(digests.keys() - sections.keys())
    )
    for name, value in sorted(sections.items()):
        if name not in digests:
            issues.append(f"Missing digest for section {name!a}")
        elif digests[name] != _section_digest(value):
            issues.append(f"SHA-256 mismatch for section {name!a}")
    return issues


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def verify_evaluation_artifacts(payload: dict[str, Any], paths: dict[str, Path]) -> list[str]:
    """Compare separately stored run files with the bundle's recorded role digests."""
    if EVALUATION_ARTIFACTS_KEY not in payload:
        return ["Missing evaluation artifact checksums"]
    inventory = payload[EVALUATION_ARTIFACTS_KEY]
    if (
        not isinstance(inventory, dict)
        or inventory.keys() != {"version", "sha256"}
        or type(inventory["version"]) is not int
        or inventory["version"] != EVALUATION_ARTIFACTS_VERSION
    ):
        return ["Malformed evaluation artifact checksums"]
    digests = inventory["sha256"]
    if (
        not isinstance(digests, dict)
        or not REQUIRED_ARTIFACT_ROLES <= digests.keys() <= ARTIFACT_ROLES
        or not all(
            isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value)
            for value in digests.values()
        )
    ):
        return ["Malformed evaluation artifact checksums"]
    issues = [
        f"Missing file for evaluation artifact {role!a}"
        for role in sorted(digests.keys() - paths.keys())
    ]
    issues.extend(
        f"Unexpected evaluation artifact role {role!a}"
        for role in sorted(paths.keys() - digests.keys())
    )
    for role in sorted(digests.keys() & paths.keys()):
        path = paths[role]
        try:
            if not path.is_file():
                raise OSError("artifact must be a regular file")
            actual = file_sha256(path)
        except OSError:
            issues.append(f"Could not read evaluation artifact {role!a}")
        else:
            if actual != digests[role]:
                issues.append(f"SHA-256 mismatch for evaluation artifact {role!a}")
    return issues


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"Duplicate JSON field {key!a}")
        obj[key] = value
    return obj


def _reject_constant(value: str) -> None:
    raise ValueError(f"Invalid JSON number {value}")


def read_bundle(path: Path, expected_sha256: str | None = None) -> dict[str, Any]:
    """Read a JSON object and optionally compare its exact bytes to a trusted digest."""
    data = path.read_bytes()
    if expected_sha256 is not None:
        if not re.fullmatch(r"[0-9a-fA-F]{64}", expected_sha256):
            raise ValueError("Expected SHA-256 must contain 64 hexadecimal characters")
        if hashlib.sha256(data).hexdigest() != expected_sha256.lower():
            raise ValueError("Bundle SHA-256 does not match the expected digest")
    return parse_json_object(data.decode("utf-8"))


def parse_json_object(text: str) -> dict[str, Any]:
    payload = json.loads(text, object_pairs_hook=_unique_object, parse_constant=_reject_constant)
    if not isinstance(payload, dict):
        raise TypeError("Bundle JSON must be an object")
    return payload
