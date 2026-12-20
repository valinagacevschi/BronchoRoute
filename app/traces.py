# Changes: write_case_state is public; view_mode event; note, node and route fields.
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
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

import paths
from app.caseref import CaseRef
from app.settings import read_settings, settings_path
from atomic_json import atomic_write_json, json_file_lock

LOCK = threading.Lock()
STATE: dict = {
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
        "node_mark_added": ("id", "ras", "label", "diameter_mm", "source"),
        "node_mark_changed": ("id", "ras", "label", "diameter_mm", "source"),
        "node_mark_deleted": ("id",),
        "route_target_set": (
            "ras", "gap_mm", "route_length_mm", "generation", "poi_kind", "target_inside_airway",
        ),
        "route_target_cleared": (),
        "route_start_set": ("ras", "node"),
        "walkthrough_set": ("fork", "value"),
        "bridge_decision": ("bridge", "decision"),
        "review_signoff": ("state",),
        "image_saved": ("file_name", "view", "size_bytes"),
        "video_recorded": ("file_name", "view", "size_bytes"),
        "report_saved": ("file_name", "size_bytes"),
        "note": ("text", "panel", "position", "station", "length"),
        "view_mode": ("view",),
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


def setting_on(name: str) -> bool:
    try:
        return read_settings().get(name, True) is not False
    except (OSError, ValueError):
        return True


def recording_enabled() -> bool:
    return setting_on("record_traces")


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


def count_failure() -> None:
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


def write_event(
    event: str, data: dict, *, force: bool = False, ids: dict | None = None
) -> None:
    if paths.viewer_only() or (not force and not recording_enabled()):
        return
    try:
        _append(event, data, ids or {})
    except Exception:
        count_failure()


def _append(event: str, data: dict, ids: dict) -> None:
    now = datetime.now(timezone.utc)
    STATE["seq"] += 1
    line = {
        "ts": now.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z",
        "seq": STATE["seq"],
        "app_session_id": STATE["app_session_id"],
        "work_session_id": STATE["work_session_id"],
        "case_id": STATE["case_id"],
        "series_hash": STATE["series_hash"],
        "event": event,
        "data": data,
        "app_version": STATE["app_version"],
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
    with LOCK:
        failures = _take_failures()
        open_app, open_work = _open_sessions()
        STATE.update(
            app_session_id=uuid.uuid4().hex, app_version=app_version, seq=0,
            work_session_id=None, case_id=None, series_hash=None,
        )
        for ids in open_work:
            write_event("work_session_end", {"reason": "crash"}, ids=ids)
        for app_id in open_app:
            write_event("app_session_end", {"reason": "crash"}, ids={"app_session_id": app_id})
        data = {"write_failures": failures}
        try:
            initials = _initials_only(read_settings().get("initials"))
        except (OSError, ValueError):
            initials = None
        if initials:
            data["clinician_initials"] = initials
        write_event("app_session_start", data)
        return STATE["app_session_id"]


def record(event: str, data: dict | None = None) -> None:
    if event not in CLIENT_EVENTS:
        raise ValueError(f"unknown trace event: {event}")
    with LOCK:
        write_event(event, clean_data(event, data or {}))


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


def scrub(value):
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if _DENIED_KEY.search(str(key)):
                continue
            out[key] = _initials_only(item) if key in _CLINICIAN_KEYS else scrub(item)
        return out
    if isinstance(value, list):
        return [scrub(item) for item in value]
    return value


def case_state(case_id: str) -> dict:
    """Final Case decisions from explicit allow-lists, never the whole record."""
    try:
        record = json.loads((paths.LOCAL_CASES / case_id / "case.json").read_text())
    except (OSError, ValueError):
        return {}
    return scrub({key: record[key] for key in CASE_STATE_KEYS if key in record})


def work_session_dir(work_session_id: str) -> Path:
    return traces_dir() / "work" / work_session_id


def write_case_state() -> None:
    """Write case_state.json and its event for the active Work session. Caller holds LOCK."""
    try:
        raw = json.dumps(case_state(STATE["case_id"]), indent=1).encode()
        folder = work_session_dir(STATE["work_session_id"])
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "case_state.json").write_bytes(raw)
    except Exception:
        count_failure()
        return
    write_event("case_state", {
        "file": "case_state.json",
        "sha256": hashlib.sha256(raw).hexdigest(),
        "size_bytes": len(raw),
    })


def _end_work_session(reason: str) -> None:
    if STATE["work_session_id"] is not None:
        if not paths.viewer_only() and recording_enabled():
            write_case_state()
        write_event("work_session_end", {"reason": reason})
        STATE.update(work_session_id=None, case_id=None, series_hash=None)


def end_work_session(reason: str) -> None:
    with LOCK:
        _end_work_session(reason)


def record_toggle(name: str, enabled: bool) -> None:
    with LOCK:
        write_event("trace_toggle", {"setting": name, "enabled": enabled}, force=True)


def start_work_session(case_id: str, reason: str) -> str | None:
    CaseRef.parse(case_id)
    with LOCK:
        # A page load of the Case already being worked is not a new Work session.
        if reason == "reopen" and STATE["case_id"] == case_id and STATE["work_session_id"]:
            return STATE["work_session_id"]
        _end_work_session("switch")
        STATE.update(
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
        write_event("work_session_start", data)
        return STATE["work_session_id"]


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
    with LOCK:
        if STATE["app_session_id"] is None:
            return
        _end_work_session("quit")
        write_event("app_session_end", {"reason": "quit"})


# --- server-originated events ----------------------------------------------------


def emit(event: str, data: dict, case_id: str | None = None) -> None:
    """Record an event from server code. Never raises.

    With case_id, only writes while that Case's Work session is open, so a late
    job of another Case cannot be tagged with the wrong session.
    """
    try:
        with LOCK:
            if case_id is not None and STATE["case_id"] != case_id:
                return
            write_event(event, data)
    except Exception:
        pass


def end_work_session_for(case_id: str, reason: str) -> None:
    """End the open Work session when it belongs to case_id. Never raises."""
    try:
        with LOCK:
            if STATE["case_id"] == case_id:
                _end_work_session(reason)
    except Exception:
        pass


def try_start_work_session(case_id: str, reason: str) -> None:
    try:
        start_work_session(case_id, reason)
    except Exception:
        pass


def active_case_id() -> str | None:
    return STATE["case_id"]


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
