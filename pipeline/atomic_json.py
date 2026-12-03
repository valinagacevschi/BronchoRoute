"""Cross-process locked atomic JSON writes (tempfile + fsync + os.replace)."""

from __future__ import annotations

import json
import os
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

try:
    import fcntl
except ImportError:  # POSIX-only; Windows uses msvcrt below.
    fcntl = None
try:
    import msvcrt
except ImportError:
    msvcrt = None

_IS_WINDOWS = sys.platform == "win32"

_LOCK_BYTES = 1


def _lock_blocking(lock_fd) -> None:
    if _IS_WINDOWS:
        if msvcrt is None:
            raise RuntimeError("msvcrt locking is required on Windows")
        lock_fd.seek(0)
        getattr(msvcrt, "locking")(lock_fd.fileno(), getattr(msvcrt, "LK_LOCK", 1), _LOCK_BYTES)
        return
    if fcntl is None:
        raise RuntimeError("fcntl locking is required on POSIX")
    fcntl.flock(lock_fd.fileno(), fcntl.LOCK_EX)


def _unlock_blocking(lock_fd) -> None:
    if _IS_WINDOWS:
        if msvcrt is None:
            raise RuntimeError("msvcrt locking is required on Windows")
        lock_fd.seek(0)
        getattr(msvcrt, "locking")(lock_fd.fileno(), getattr(msvcrt, "LK_UNLCK", 0), _LOCK_BYTES)
        return
    if fcntl is None:
        raise RuntimeError("fcntl locking is required on POSIX")
    fcntl.flock(lock_fd.fileno(), fcntl.LOCK_UN)


@contextmanager
def json_file_lock(path: Path) -> Iterator[None]:
    """Hold an exclusive lock on `<path>.lock` for a read-modify-write."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = Path(str(path) + ".lock")
    with open(lock_path, "a+", encoding="utf-8") as lock_fd:
        _lock_blocking(lock_fd)
        try:
            yield
        finally:
            _unlock_blocking(lock_fd)


def atomic_write_json(path: Path, data: Any) -> None:
    """Write JSON via a unique temp file, fsync, then os.replace."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as tmp:
            json.dump(data, tmp, indent=2)
            tmp.write("\n")
            tmp.flush()
            os.fsync(tmp.fileno())
            tmp_name = tmp.name
        os.replace(tmp_name, path)
        tmp_name = None
    finally:
        if tmp_name is not None:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
