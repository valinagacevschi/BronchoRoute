# Changes: new; report-snapshot trace events split out of traces.py.
"""Trace events and files for Report snapshots added and removed."""

from __future__ import annotations

import hashlib

import paths
from app import traces

def _snapshot_name(number: int) -> str:
    return f"snapshots/{int(number):04d}.jpg"


def _save_snapshot_file(number: int, image: bytes) -> tuple[str, str]:
    name = _snapshot_name(number)
    target = traces.work_session_dir(traces.STATE["work_session_id"]) / name
    if not target.is_file():
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(image)
    return name, hashlib.sha256(image).hexdigest()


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
            name, digest = _save_snapshot_file(number, image)
        except Exception:
            traces.count_failure()
            return
        traces.write_event("snapshot_added", {
            "snapshot_id": number,
            "file": name,
            "sha256": digest,
            "size_bytes": len(image),
            "view": capture.view,
            "simulated": capture.simulated,
            "position": capture.station,
            "endpoint": list(capture.endpoint),
        })


def snapshot_removed(case_id: str, number: int, image: bytes | None) -> None:
    """Record the removal; the image stays in this Work session's folder."""
    with traces.LOCK:
        if not _snapshot_ready(case_id, image):
            return
        try:
            name, _ = _save_snapshot_file(number, image)
        except Exception:
            traces.count_failure()
            return
        traces.write_event("snapshot_removed", {"snapshot_id": number, "file": name})


