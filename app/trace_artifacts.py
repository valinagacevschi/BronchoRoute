# Changes: new; trace artifact bundle split out of traces.py.
"""Copy a Case's 3D artifacts into the open Work session's trace folder."""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import paths
from app import traces

_MASK_TEXT_FIELDS = ("descrip", "aux_file", "intent_name", "db_name")
_META_NAMES = frozenset({"job.json", "run.json"})


def _copy_mask(src: Path, dst: Path) -> None:
    """Re-save a NIfTI with free-text header fields blanked; geometry is kept."""
    import nibabel as nib

    img = nib.load(src)
    for field in _MASK_TEXT_FIELDS:
        try:
            img.header[field] = b""
        except (KeyError, ValueError):
            pass
    dst.parent.mkdir(parents=True, exist_ok=True)
    nib.save(img, dst)


def _copy_meta(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(json.dumps(traces.scrub(json.loads(src.read_text())), indent=1))


def _copy_plain(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dst)


def _bundle_plan(case_id: str) -> list[tuple[Path, str, object]]:
    """(source, name inside the bundle, copier). The CT and crop caches never appear."""
    plan: list[tuple[Path, str, object]] = []
    web = paths.LOCAL_CASES / case_id / "web"
    for src in sorted(web.rglob("*")) if web.is_dir() else []:
        if src.is_file():
            plan.append((src, f"web/{src.relative_to(web).as_posix()}", _copy_plain))
    ts = paths.TS_OUT / case_id
    for src in sorted(ts.rglob("*")) if ts.is_dir() else []:
        if not src.is_file():
            continue
        rel = src.relative_to(ts).as_posix()
        if src.name.endswith(".nii.gz"):
            plan.append((src, f"masks/{rel}", _copy_mask))
        elif src.name in _META_NAMES:
            plan.append((src, f"meta/{rel.replace('/', '_')}", _copy_meta))
        elif src.name in {"effective_graph.json"}:
            plan.append((src, f"graphs/{src.name}", _copy_plain))
        elif src.name in {"nodule_instances.json", "nodule_contours.json"}:
            plan.append((src, f"nodules/{src.name}", _copy_plain))
        elif src.name == "airway_bridges.json":
            plan.append((src, f"bridges/{src.name}", _copy_plain))
    raw_graph = paths.OUT / case_id / f"{case_id}_graph.json"
    if raw_graph.is_file():
        plan.append((raw_graph, f"graphs/{raw_graph.name}", _copy_plain))
    return plan


def capture_artifacts(case_id: str) -> None:
    """At job success: copy this Case's constructed artifacts into its Work session folder.

    The copy can take seconds, so it runs outside the writer lock; only the
    final event is written under it, tagged with the session that was open.
    """
    with traces.LOCK:
        if (
            paths.viewer_only()
            or traces.STATE["work_session_id"] is None
            or traces.STATE["case_id"] != case_id
            or not traces.recording_enabled()
            or not traces.setting_on("keep_trace_artifacts")
        ):
            return
        ids = {
            "work_session_id": traces.STATE["work_session_id"],
            "case_id": traces.STATE["case_id"],
            "series_hash": traces.STATE["series_hash"],
        }
    try:
        folder = traces.work_session_dir(ids["work_session_id"]) / "artifacts"
        rows = []
        for src, name, copier in _bundle_plan(case_id):
            dst = folder / name
            copier(src, dst)
            raw = dst.read_bytes()
            rows.append({
                "file": name,
                "size_bytes": len(raw),
                "sha256": hashlib.sha256(raw).hexdigest(),
            })
        (folder / "manifest.json").write_text(json.dumps({"files": rows}, indent=1))
    except Exception:
        with traces.LOCK:
            traces.count_failure()
        return
    with traces.LOCK:
        traces.write_event("artifacts_saved", {
            "file_count": len(rows),
            "total_bytes": sum(r["size_bytes"] for r in rows),
        }, ids=ids)


