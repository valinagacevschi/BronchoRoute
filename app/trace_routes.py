# Changes: new; usage-trace HTTP routes split out of server.py.
"""Usage-trace routes. The sidecar is the only trace writer (app/traces.py)."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app import trace_export, traces
from app.cases import UnknownCase

router = APIRouter()


class AppSessionBody(BaseModel):
    app_version: str | None = None


@router.post("/api/traces/app-session")
def api_traces_app_session(body: AppSessionBody):
    return {"app_session_id": traces.start_app_session(body.app_version)}


class TraceEventBody(BaseModel):
    event: str
    data: dict[str, Any] = Field(default_factory=dict)


@router.post("/api/traces/events")
def api_traces_event(body: TraceEventBody):
    try:
        traces.record(body.event, body.data)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"ok": True}


@router.get("/api/traces/size")
def api_traces_size():
    return {"bytes": trace_export.traces_size()}


@router.post("/api/traces/export")
def api_traces_export():
    try:
        return trace_export.export_zip()
    except trace_export.NoTraces as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except OSError as exc:
        raise HTTPException(status_code=500, detail="Could not write the export file") from exc


@router.post("/api/traces/app-session/end")
def api_traces_app_session_end():
    traces.end_app_session()
    return {"ok": True}


class WorkSessionBody(BaseModel):
    case_id: str
    reason: Literal["import", "reopen", "reprocess"]


@router.post("/api/traces/work-session")
def api_traces_work_session(body: WorkSessionBody):
    try:
        return {"work_session_id": traces.start_work_session(body.case_id, body.reason)}
    except UnknownCase as exc:
        raise HTTPException(status_code=404, detail="case not found") from exc


class WorkSessionEndBody(BaseModel):
    reason: Literal["switch", "delete", "quit"]


@router.post("/api/traces/work-session/end")
def api_traces_work_session_end(body: WorkSessionEndBody):
    traces.end_work_session(body.reason)
    return {"ok": True}
