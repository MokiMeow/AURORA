"""Write local artifacts without exposing incomplete files to readers."""

import os
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import BinaryIO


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
def atomic_output(path: Path) -> Iterator[BinaryIO]:
    """Publish a complete file with a same-directory replacement."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = None
    try:
        with NamedTemporaryFile(dir=path.parent, delete=False) as temporary:
            temporary_path = Path(temporary.name)
            yield temporary
            temporary.flush()
            os.fsync(temporary.fileno())
        temporary_path.replace(path)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def write_atomic(path: Path, data: bytes) -> None:
    with atomic_output(path) as stream:
        stream.write(data)
