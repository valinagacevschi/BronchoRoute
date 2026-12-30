# Changes: retry Windows byte locks and transient atomic replacement failures.
"""Cross-process locked atomic JSON writes (tempfile + fsync + os.replace)."""

from __future__ import annotations

import errno
import json
import os
import sys
import tempfile
import time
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
        deadline = time.monotonic() + 10
        while True:
            lock_fd.seek(0)
            try:
                msvcrt.locking(lock_fd.fileno(), msvcrt.LK_NBLCK, _LOCK_BYTES)
                break
            except OSError as exc:
                if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                    raise
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.05)
        return
    if fcntl is None:
        raise RuntimeError("fcntl locking is required on POSIX")
    fcntl.flock(lock_fd.fileno(), fcntl.LOCK_EX)


def _unlock_blocking(lock_fd) -> None:
    if _IS_WINDOWS:
        if msvcrt is None:
            raise RuntimeError("msvcrt locking is required on Windows")
        lock_fd.seek(0)
        msvcrt.locking(lock_fd.fileno(), msvcrt.LK_UNLCK, _LOCK_BYTES)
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
    with open(lock_path, "a+b") as lock_fd:
        _lock_blocking(lock_fd)
        try:
            # msvcrt can lock past EOF. Initialize the byte while holding the
            # lock so a concurrent first opener cannot write into a locked file.
            if _IS_WINDOWS and lock_fd.seek(0, os.SEEK_END) == 0:
                lock_fd.write(b"\0")
                lock_fd.flush()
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
            tmp_name = tmp.name
            json.dump(data, tmp, indent=2)
            tmp.write("\n")
            tmp.flush()
            os.fsync(tmp.fileno())
        for attempt in range(5):
            try:
                os.replace(tmp_name, path)
                break
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.025 * (attempt + 1))
        tmp_name = None
    finally:
        if tmp_name is not None:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
