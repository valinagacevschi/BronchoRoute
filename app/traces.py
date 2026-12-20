# Changes: new; single writer for local usage traces (issue #5).
"""Usage traces: the sidecar is the only writer.

Events append to traces/YYYY-MM-DD.jsonl under the data root. Each line is one
envelope: ts, seq, app_session_id, work_session_id, case_id, series_hash,
event, data, app_version.
"""

from __future__ import annotations

import functools
import hashlib
import json
import re
import shutil
import threading
import zipfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

import paths
from app.caseref import CaseRef
from app.settings import read_settings, settings_path
from atomic_json import atomic_write_json, json_file_lock

_lock = threading.Lock()
_state: dict = {
    "app_session_id": None, "app_version": None, "seq": 0,
    "work_session_id": None, "case_id": None, "series_hash": None,
}
MAX_EVENT_BYTES = 64 * 1024


# Renderer-postable events and the only data fields each may carry. New fields
# stay out until listed here. Server-owned events (session start/end, toggles,
# export) are written by this module and are not postable.
_POS = ("position",)
CLIENT_EVENTS: dict[str, frozenset[str]] = {
    name: frozenset(fields)
    for name, fields in {
        "panel_switch": ("panel",),
        "preset_change": ("preset",),
        "overlay_toggle": ("overlay", "on"),
        "route_position": ("start", "end", "count"),
        "fly_play": _POS,
        "fly_pause": _POS,
        "lesion_marked": ("ras", "diameter_mm"),
        "lesion_confirmed": ("ras", "diameter_mm"),
        "lesion_cleared": (),
        "candidate_picked": ("index",),
        "node_mark_added": ("id", "ras", "label"),
        "node_mark_changed": ("id", "ras", "label"),
        "node_mark_deleted": ("id",),
        "route_target_set": ("ras", "gap_mm"),
        "route_target_cleared": (),
        "route_start_set": ("ras", "node"),
        "walkthrough_set": ("fork", "value"),
        "bridge_decision": ("bridge", "decision"),
        "review_signoff": ("state",),
        "image_saved": ("file_name", "view", "size_bytes"),
        "video_recorded": ("file_name", "view", "size_bytes"),
        "report_saved": ("file_name", "size_bytes"),
        "note": ("text", "panel", "position"),
        "app_error": ("kind",),
    }.items()
}
MAX_VALUE_CHARS = 20_000


def _scalar(value) -> bool:
    return value is None or isinstance(value, (bool, int, float)) or (
        isinstance(value, str) and len(value) <= MAX_VALUE_CHARS
    )


def clean_data(event: str, data: dict) -> dict:
    """Keep only listed fields holding scalars or flat lists of scalars."""
    allowed = CLIENT_EVENTS[event]
    kept = {}
    for key, value in data.items():
        if key not in allowed:
            continue
        if _scalar(value) or (isinstance(value, list) and all(_scalar(v) for v in value)):
            kept[key] = value
    return kept


def traces_dir() -> Path:
    return paths.PIPELINE / "traces"


def _setting_on(name: str) -> bool:
    try:
        return read_settings().get(name, True) is not False
    except (OSError, ValueError):
        return True


def recording_enabled() -> bool:
    return _setting_on("record_traces")


_install_ids: dict[str, str] = {}


def install_id() -> str:
    """Random per-install UUID kept with the other settings."""
    target = settings_path()
    cached = _install_ids.get(str(target))
    if cached:
        return cached
    with json_file_lock(target):
        data = read_settings(target)
        value = data.get("install_id")
        if not isinstance(value, str):
            value = str(uuid.uuid4())
            atomic_write_json(target, {**data, "install_id": value})
    _install_ids[str(target)] = value
    return value


def _failures_file() -> Path:
    return traces_dir() / ".write_failures"


def _count_failure() -> None:
    try:
        target = _failures_file()
        count = int(target.read_text()) if target.is_file() else 0
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(str(count + 1))
    except Exception:
        pass


def _take_failures() -> int:
    try:
        target = _failures_file()
        count = int(target.read_text())
        target.unlink()
        return count
    except Exception:
        return 0


def _write(
    event: str, data: dict, *, force: bool = False, ids: dict | None = None
) -> None:
    if paths.viewer_only() or (not force and not recording_enabled()):
        return
    try:
        _append(event, data, ids or {})
    except Exception:
        _count_failure()


def _append(event: str, data: dict, ids: dict) -> None:
    now = datetime.now(timezone.utc)
    _state["seq"] += 1
    line = {
        "ts": now.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z",
        "seq": _state["seq"],
        "app_session_id": _state["app_session_id"],
        "work_session_id": _state["work_session_id"],
        "case_id": _state["case_id"],
        "series_hash": _state["series_hash"],
        "event": event,
        "data": data,
        "app_version": _state["app_version"],
        "install_id": install_id(),
        **ids,
    }
    encoded = json.dumps(line, separators=(",", ":")) + "\n"
    if len(encoded.encode()) > MAX_EVENT_BYTES:
        raise ValueError("trace event over size cap")
    target = traces_dir() / f"{now.strftime('%Y-%m-%d')}.jsonl"
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a") as handle:
        handle.write(encoded)


def start_app_session(app_version: str | None) -> str:
    with _lock:
        failures = _take_failures()
        open_app, open_work = _open_sessions()
        _state.update(
            app_session_id=uuid.uuid4().hex, app_version=app_version, seq=0,
            work_session_id=None, case_id=None, series_hash=None,
        )
        for ids in open_work:
            _write("work_session_end", {"reason": "crash"}, ids=ids)
        for app_id in open_app:
            _write("app_session_end", {"reason": "crash"}, ids={"app_session_id": app_id})
        data = {"write_failures": failures}
        try:
            initials = _initials_only(read_settings().get("initials"))
        except (OSError, ValueError):
            initials = None
        if initials:
            data["clinician_initials"] = initials
        _write("app_session_start", data)
        return _state["app_session_id"]


def record(event: str, data: dict | None = None) -> None:
    if event not in CLIENT_EVENTS:
        raise ValueError(f"unknown trace event: {event}")
    with _lock:
        _write(event, clean_data(event, data or {}))


def _source(case_id: str) -> dict:
    try:
        record = json.loads((paths.LOCAL_CASES / case_id / "case.json").read_text())
        source = record.get("source")
    except (OSError, ValueError, AttributeError):
        return {}
    return source if isinstance(source, dict) else {}


def _series_hash(case_id: str) -> str | None:
    value = _source(case_id).get("series_uid_sha256")
    return value if isinstance(value, str) else None


_CT_FACT_KEYS = ("spacing_mm", "size", "kernel_class", "contrast", "z_span_mm")


def ct_facts(case_id: str) -> dict:
    """Non-identifying scan facts from an explicit allow-list."""
    source = _source(case_id)
    return {key: source[key] for key in _CT_FACT_KEYS if source.get(key) is not None}


CASE_STATE_KEYS = (
    "lesion", "lesions", "route_target", "route_start", "node_marks", "candidates",
    "bridge_evidence", "bridge_decisions", "corrections", "review_signoff",
    "walkthrough", "versions",
)
_CLINICIAN_KEYS = frozenset(
    {"clinician", "confirmed_by", "by", "decided_by", "reviewer", "reviewed_by", "signed_by"}
)
_DENIED_KEY = re.compile(r"path|uid|folder|archive|descr|study|patient|file", re.I)
_INITIALS = re.compile(r"(?:[A-Za-z]\.?){1,4}")


def _initials_only(value) -> str | None:
    """'Role, A.B.' -> 'A.B.'; anything else is dropped."""
    if not isinstance(value, str):
        return None
    tail = value.rsplit(",", 1)[-1].strip()
    return tail if _INITIALS.fullmatch(tail) else None


def _scrub(value):
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if _DENIED_KEY.search(str(key)):
                continue
            out[key] = _initials_only(item) if key in _CLINICIAN_KEYS else _scrub(item)
        return out
    if isinstance(value, list):
        return [_scrub(item) for item in value]
    return value


def case_state(case_id: str) -> dict:
    """Final Case decisions from explicit allow-lists, never the whole record."""
    try:
        record = json.loads((paths.LOCAL_CASES / case_id / "case.json").read_text())
    except (OSError, ValueError):
        return {}
    return _scrub({key: record[key] for key in CASE_STATE_KEYS if key in record})


def work_session_dir(work_session_id: str) -> Path:
    return traces_dir() / "work" / work_session_id


def _write_case_state() -> None:
    try:
        raw = json.dumps(case_state(_state["case_id"]), indent=1).encode()
        folder = work_session_dir(_state["work_session_id"])
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "case_state.json").write_bytes(raw)
    except Exception:
        _count_failure()
        return
    _write("case_state", {
        "file": "case_state.json",
        "sha256": hashlib.sha256(raw).hexdigest(),
        "size_bytes": len(raw),
    })


def _end_work_session(reason: str) -> None:
    if _state["work_session_id"] is not None:
        if not paths.viewer_only() and recording_enabled():
            _write_case_state()
        _write("work_session_end", {"reason": reason})
        _state.update(work_session_id=None, case_id=None, series_hash=None)


def end_work_session(reason: str) -> None:
    with _lock:
        _end_work_session(reason)


def record_toggle(name: str, enabled: bool) -> None:
    with _lock:
        _write("trace_toggle", {"setting": name, "enabled": enabled}, force=True)


def start_work_session(case_id: str, reason: str) -> str | None:
    CaseRef.parse(case_id)
    with _lock:
        # A page load of the Case already being worked is not a new Work session.
        if reason == "reopen" and _state["case_id"] == case_id and _state["work_session_id"]:
            return _state["work_session_id"]
        _end_work_session("switch")
        _state.update(
            work_session_id=uuid.uuid4().hex,
            case_id=case_id,
            series_hash=_series_hash(case_id),
        )
        data = {"reason": reason}
        facts = ct_facts(case_id)
        if facts:
            data["ct_facts"] = facts
        versions = {
            "tool": _source(case_id).get("import_tool_version"),
            "pipeline": getattr(paths, "PIPELINE_VERSION", None),
        }
        data["versions"] = {k: v for k, v in versions.items() if v is not None}
        _write("work_session_start", data)
        return _state["work_session_id"]


def _open_sessions() -> tuple[list[str], list[dict]]:
    """App and Work sessions that have a start line but no end line on disk."""
    apps: dict[str, bool] = {}
    works: dict[str, dict] = {}
    try:
        files = sorted(traces_dir().glob("*.jsonl"))
    except OSError:
        return [], []
    for path in files:
        try:
            rows = path.read_text().splitlines()
        except OSError:
            continue
        for row in rows:
            try:
                e = json.loads(row)
                name, app_id, work_id = e["event"], e["app_session_id"], e["work_session_id"]
            except (ValueError, KeyError, TypeError):
                continue
            if name == "app_session_start":
                apps[app_id] = True
            elif name == "app_session_end":
                apps.pop(app_id, None)
            elif name == "work_session_start":
                works[work_id] = {
                    "app_session_id": app_id, "work_session_id": work_id,
                    "case_id": e.get("case_id"), "series_hash": e.get("series_hash"),
                }
            elif name == "work_session_end":
                works.pop(work_id, None)
    return list(apps), list(works.values())


def end_app_session() -> None:
    with _lock:
        if _state["app_session_id"] is None:
            return
        _end_work_session("quit")
        _write("app_session_end", {"reason": "quit"})


# --- artifact bundle -------------------------------------------------------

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
    dst.write_text(json.dumps(_scrub(json.loads(src.read_text())), indent=1))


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
    with _lock:
        if (
            paths.viewer_only()
            or _state["work_session_id"] is None
            or _state["case_id"] != case_id
            or not recording_enabled()
            or not _setting_on("keep_trace_artifacts")
        ):
            return
        ids = {
            "work_session_id": _state["work_session_id"],
            "case_id": _state["case_id"],
            "series_hash": _state["series_hash"],
        }
    try:
        folder = work_session_dir(ids["work_session_id"]) / "artifacts"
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
        with _lock:
            _count_failure()
        return
    with _lock:
        _write("artifacts_saved", {
            "file_count": len(rows),
            "total_bytes": sum(r["size_bytes"] for r in rows),
        }, ids=ids)


# --- report snapshots --------------------------------------------------------


def _snapshot_name(number: int) -> str:
    return f"snapshots/{int(number):04d}.jpg"


def _save_snapshot_file(number: int, image: bytes) -> tuple[str, str]:
    name = _snapshot_name(number)
    target = work_session_dir(_state["work_session_id"]) / name
    if not target.is_file():
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(image)
    return name, hashlib.sha256(image).hexdigest()


def _snapshot_ready(case_id: str, image: bytes | None) -> bool:
    return (
        image is not None
        and not paths.viewer_only()
        and _state["work_session_id"] is not None
        and _state["case_id"] == case_id
        and recording_enabled()
    )


def snapshot_added(case_id: str, number: int, image: bytes | None, capture) -> None:
    with _lock:
        if not _snapshot_ready(case_id, image):
            return
        try:
            name, digest = _save_snapshot_file(number, image)
        except Exception:
            _count_failure()
            return
        _write("snapshot_added", {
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
    with _lock:
        if not _snapshot_ready(case_id, image):
            return
        try:
            name, _ = _save_snapshot_file(number, image)
        except Exception:
            _count_failure()
            return
        _write("snapshot_removed", {"snapshot_id": number, "file": name})


# --- size and export -----------------------------------------------------------


class NoTraces(LookupError):
    """Nothing has been recorded yet."""


def traces_size() -> int:
    folder = traces_dir()
    if not folder.is_dir():
        return 0
    return sum(p.stat().st_size for p in folder.rglob("*") if p.is_file())


def _manifest() -> dict:
    counts: dict[str, int] = {}
    days = []
    app_version = None
    for path in sorted(traces_dir().glob("*.jsonl")):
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
        "install_id": install_id(),
        "event_counts": counts,
        "date_range": {"first": days[0], "last": days[-1]},
    }


def export_zip() -> dict:
    """Zip the whole traces tree plus a manifest into the user's Downloads folder."""
    downloads = (Path.home() / "Downloads").resolve()
    if not downloads.is_dir():
        raise OSError("Downloads folder not found")
    with _lock:
        if not list(traces_dir().glob("*.jsonl")):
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
        _write("trace_export", {"file_name": name})
        manifest = _manifest()
        with handle, zipfile.ZipFile(handle, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("manifest.json", json.dumps(manifest, indent=1))
            root = traces_dir()
            for path in sorted(root.rglob("*")):
                if path.is_file() and not path.name.startswith("."):
                    archive.write(path, f"traces/{path.relative_to(root).as_posix()}")
    return {"file_name": name, "size_bytes": (downloads / name).stat().st_size}


# --- server-originated events ----------------------------------------------------


def emit(event: str, data: dict, case_id: str | None = None) -> None:
    """Record an event from server code. Never raises.

    With case_id, only writes while that Case's Work session is open, so a late
    job of another Case cannot be tagged with the wrong session.
    """
    try:
        with _lock:
            if case_id is not None and _state["case_id"] != case_id:
                return
            _write(event, data)
    except Exception:
        pass


def end_work_session_for(case_id: str, reason: str) -> None:
    """End the open Work session when it belongs to case_id. Never raises."""
    try:
        with _lock:
            if _state["case_id"] == case_id:
                _end_work_session(reason)
    except Exception:
        pass


def try_start_work_session(case_id: str, reason: str) -> None:
    try:
        start_work_session(case_id, reason)
    except Exception:
        pass


def active_case_id() -> str | None:
    return _state["case_id"]


def planning(event: str, data: dict, case_id: str) -> None:
    """Record a planning decision from an API route, through the same field allow-list."""
    try:
        emit(event, clean_data(event, data), case_id=case_id)
    except Exception:
        pass


def save_settings(patch, put):
    """Run put(patch) and log a record_traces switch: off before the write, on after it."""
    want = patch.get("record_traces") if isinstance(patch, dict) else None
    was_on = recording_enabled()
    if want is False and was_on:
        record_toggle("record_traces", False)
    saved = put(patch)
    if want is True and not was_on:
        record_toggle("record_traces", True)
    return saved


def traced(event: str, data=lambda result, **route_args: {}):
    """Route decorator: record a planning event after the handler succeeds.

    `data(result, **route_args)` builds the payload from the handler result and
    its path and body arguments. The handler needs a `case_id` argument.
    """
    def decorate(handler):
        @functools.wraps(handler)
        def wrapper(**route_args):
            result = handler(**route_args)
            planning(event, data(result, **route_args), route_args["case_id"])
            return result
        return wrapper
    return decorate
