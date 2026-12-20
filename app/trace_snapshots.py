# Changes: snapshot events use Work-session-local indexes and carry route length.
"""Trace events and files for Report snapshots added and removed."""

from __future__ import annotations

import hashlib

import paths
from app import traces

# (work_session_id, sqlite snapshot number) -> index within that Work session.
_INDEXES: dict[tuple[str, int], int] = {}


def _snapshot_name(index: int) -> str:
    return f"snapshots/{int(index):04d}.jpg"


def _next_index(work_session_id: str) -> int:
    folder = traces.work_session_dir(work_session_id) / "snapshots"
    stems = [int(p.stem) for p in folder.glob("*.jpg") if p.stem.isdigit()] if folder.is_dir() else []
    return max(stems, default=0) + 1


def _save_snapshot_file(number: int, image: bytes) -> tuple[int, str, str]:
    work_session_id = traces.STATE["work_session_id"]
    key = (work_session_id, int(number))
    index = _INDEXES.get(key)
    if index is None:
        index = _INDEXES[key] = _next_index(work_session_id)
    name = _snapshot_name(index)
    target = traces.work_session_dir(work_session_id) / name
    if not target.is_file():
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(image)
    return index, name, hashlib.sha256(image).hexdigest()


def _snapshot_ready(case_id: str, image: bytes | None) -> bool:
    return (
        image is not None
        and not paths.viewer_only()
        and traces.STATE["work_session_id"] is not None
        and traces.STATE["case_id"] == case_id
        and traces.recording_enabled()
    )


def snapshot_added(case_id: str, number: int, image: bytes | None, capture) -> None:
    with traces.LOCK:
        if not _snapshot_ready(case_id, image):
            return
        try:
            index, name, digest = _save_snapshot_file(number, image)
        except Exception:
            traces.count_failure()
            return
        traces.write_event("snapshot_added", {
            "index": index,
            "file": name,
            "sha256": digest,
            "size_bytes": len(image),
            "view": capture.view,
            "simulated": capture.simulated,
            "position": capture.station,
            "length": capture.length,
            "endpoint": list(capture.endpoint),
        })


def snapshot_removed(case_id: str, number: int, image: bytes | None) -> None:
    """Record the removal; the image stays in this Work session's folder."""
    with traces.LOCK:
        if not _snapshot_ready(case_id, image):
            return
        try:
            index, name, _ = _save_snapshot_file(number, image)
        except Exception:
            traces.count_failure()
            return
        traces.write_event("snapshot_removed", {"index": index, "file": name})


