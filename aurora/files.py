"""Write local artifacts without exposing incomplete files to readers."""

import hashlib
import os
import sqlite3
import time
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import IO

_WINDOWS_REPLACE_RETRY_SECONDS = (0.004, 0.008, 0.016, 0.032)


def _replace(source: Path, destination: Path) -> None:
    for delay in (*_WINDOWS_REPLACE_RETRY_SECONDS, None):
        try:
            source.replace(destination)
            return
        except PermissionError as exc:
            if (
                os.name != "nt"
                or getattr(exc, "winerror", None) not in {5, 32, 33}
                or delay is None
            ):
                raise
        time.sleep(delay)


@contextmanager
def artifact_lock(path: Path) -> Iterator[Path]:
    """Serialize local read-modify-write operations on an artifact."""
    path = path.resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = path.with_name(path.name + ".lock.sqlite3")
    # SQLite releases the write lock when the connection or process exits.
    with closing(sqlite3.connect(lock, timeout=10, isolation_level=None)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        yield path


@contextmanager
def atomic_output(path: Path) -> Iterator[IO[bytes]]:
    """Publish a complete file with a same-directory replacement."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = None
    try:
        with NamedTemporaryFile(dir=path.parent, delete=False) as temporary:
            temporary_path = Path(temporary.name)
            yield temporary.file
            temporary.flush()
            os.fsync(temporary.fileno())
        _replace(temporary_path, path)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def write_atomic(path: Path, data: bytes) -> None:
    with atomic_output(path) as stream:
        stream.write(data)


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()
