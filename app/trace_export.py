# Changes: mid-session export writes the active Work session case state first.
"""Trace folder size and the zip export written to Downloads."""

from __future__ import annotations

import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import paths
from app import traces

class NoTraces(LookupError):
    """Nothing has been recorded yet."""


def traces_size() -> int:
    folder = traces.traces_dir()
    if not folder.is_dir():
        return 0
    return sum(p.stat().st_size for p in folder.rglob("*") if p.is_file())


def _manifest() -> dict:
    counts: dict[str, int] = {}
    days = []
    app_version = None
    for path in sorted(traces.traces_dir().glob("*.jsonl")):
        days.append(path.stem)
        for row in path.read_text().splitlines():
            try:
                event = json.loads(row)
                counts[event["event"]] = counts.get(event["event"], 0) + 1
                app_version = event.get("app_version") or app_version
            except (ValueError, KeyError, TypeError):
                continue
    return {
        "app_version": app_version,
        "pipeline_version": getattr(paths, "PIPELINE_VERSION", None),
        "install_id": traces.install_id(),
        "event_counts": counts,
        "date_range": {"first": days[0], "last": days[-1]},
    }


def export_zip() -> dict:
    """Zip the whole traces tree plus a manifest into the user's Downloads folder."""
    downloads = (Path.home() / "Downloads").resolve()
    if not downloads.is_dir():
        raise OSError("Downloads folder not found")
    with traces.LOCK:
        if not list(traces.traces_dir().glob("*.jsonl")):
            raise NoTraces("no traces recorded yet")
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        number, handle = 1, None
        while handle is None:
            suffix = "" if number == 1 else f"-{number}"
            name = f"bronchoroute-traces-{stamp}{suffix}.zip"
            try:
                handle = (downloads / name).open("xb")
            except FileExistsError:
                number += 1
        if (
            not paths.viewer_only()
            and traces.recording_enabled()
            and traces.STATE["work_session_id"] is not None
        ):
            traces.write_case_state()
        traces.write_event("trace_export", {"file_name": name})
        manifest = _manifest()
        with handle, zipfile.ZipFile(handle, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("manifest.json", json.dumps(manifest, indent=1))
            root = traces.traces_dir()
            for path in sorted(root.rglob("*")):
                if path.is_file() and not path.name.startswith("."):
                    archive.write(path, f"traces/{path.relative_to(root).as_posix()}")
    return {"file_name": name, "size_bytes": (downloads / name).stat().st_size}


