"""Regression tests for native Windows sharing behavior during replacement."""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from aurora.files import write_atomic

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows file sharing behavior")


def test_replacement_recovers_when_a_reader_releases_its_handle(tmp_path: Path, monkeypatch):
    artifact = tmp_path / "receipt.json"
    artifact.write_bytes(b"last-good")
    delays = []
    with artifact.open("rb") as reader:

        def release(delay: float) -> None:
            delays.append(delay)
            assert reader.read() == b"last-good"
            reader.close()

        monkeypatch.setattr("aurora.files.time", SimpleNamespace(sleep=release))
        write_atomic(artifact, b"next-complete")
    assert delays == [0.004]
    assert artifact.read_bytes() == b"next-complete"


def test_sustained_windows_lock_preserves_existing_artifact(tmp_path: Path, monkeypatch):
    artifact = tmp_path / "receipt.json"
    artifact.write_bytes(b"last-good")
    delays = []
    monkeypatch.setattr("aurora.files.time", SimpleNamespace(sleep=delays.append))
    with artifact.open("rb"), pytest.raises(PermissionError):
        write_atomic(artifact, b"not-published")
    assert delays == [0.004, 0.008, 0.016, 0.032]
    assert artifact.read_bytes() == b"last-good"
    assert list(tmp_path.iterdir()) == [artifact]
