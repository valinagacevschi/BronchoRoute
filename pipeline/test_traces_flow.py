# Changes: new; trace hooks for import, job, reprocess and delete (issue #5).
"""End-to-end trace flow with the fake segmentation job and a synthetic Archive."""

from __future__ import annotations

import json
import time

import pytest

import repo_root

repo_root.ensure()

pytestmark = pytest.mark.server


@pytest.fixture
def flow(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app.jobs import reset_jobs_for_tests
    from app.server import app

    for name, relative in {
        "PIPELINE": ".", "LOCAL_CASES": "data/extracted/local",
        "AEROPATH": "data/extracted/AeroPath", "OUT": "out", "TS_OUT": "ts_out",
        "TMP_DIR": "tmp", "LOG_DIR": "logs",
    }.items():
        monkeypatch.setattr(f"paths.{name}", tmp_path / relative)
    monkeypatch.setenv("BRONCHOROUTE_FAKE_SEGMENT", "1")
    monkeypatch.setenv("BRONCHOROUTE_TESTING", "1")
    monkeypatch.setenv("BRONCHOROUTE_FAKE_STEP_SECONDS", "0.05")
    reset_jobs_for_tests()
    with TestClient(app, base_url="http://127.0.0.1") as client:
        client.root = tmp_path
        yield client
        reset_jobs_for_tests()


def _events(root):
    rows = []
    for path in sorted((root / "traces").glob("*.jsonl")):
        rows += [json.loads(row) for row in path.read_text().splitlines()]
    return rows


def _wait_job(client, case_id):
    for _ in range(400):
        job = client.get(f"/api/cases/{case_id}/jobs/latest").json()
        if job["status"] in {"succeeded", "failed"}:
            return job
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def _import(client):
    from tracer_fixture import write_archive

    archive = write_archive(client.root / "input.zip")
    client.post("/api/traces/app-session", json={"app_version": "0.0.1"})
    scan = client.post("/api/imports/scan", json={"path": str(archive)}).json()
    client.put("/api/clinician", json={"role": "Clinician", "initials": "A.B."})
    res = client.post("/api/imports", json={
        "import_id": scan["import_id"], "series_key": scan["proposed"]["series_key"],
    })
    assert res.status_code == 200, res.text
    return res.json()["case_id"]


def test_import_confirm_starts_a_work_session_with_ct_facts(flow):
    case_id = _import(flow)
    _wait_job(flow, case_id)

    start = next(e for e in _events(flow.root) if e["event"] == "work_session_start")
    assert start["case_id"] == case_id
    assert start["data"]["reason"] == "import"
    facts = start["data"]["ct_facts"]
    assert set(facts) <= {"spacing_mm", "size", "kernel_class", "contrast", "z_span_mm"}
    assert facts["spacing_mm"] and facts["size"]
    assert start["series_hash"]
    blob = json.dumps(start)
    for leaked in ("series_description", "folder", "study", "SERIES"):
        assert leaked not in blob


def test_job_events_record_steps_outcome_and_duration(flow):
    case_id = _import(flow)
    _wait_job(flow, case_id)

    names = [e["event"] for e in _events(flow.root)]
    assert "job_started" in names and "job_finished" in names
    steps = [e["data"]["step"] for e in _events(flow.root) if e["event"] == "job_step"]
    assert steps and steps[0] == "reading"
    finished = next(e for e in _events(flow.root) if e["event"] == "job_finished")
    assert finished["data"]["status"] == "succeeded"
    assert finished["data"]["duration_s"] >= 0
    assert names.index("job_started") < names.index("job_finished")
    assert finished["work_session_id"] is not None


def test_failed_job_is_recorded_without_free_text(flow, monkeypatch):
    monkeypatch.setenv("BRONCHOROUTE_FAKE_FAIL", "1")
    case_id = _import(flow)
    assert _wait_job(flow, case_id)["status"] == "failed"
    finished = next(e for e in _events(flow.root) if e["event"] == "job_finished")
    assert finished["data"]["status"] == "failed"
    assert set(finished["data"]) <= {"status", "duration_s", "step"}


def test_reprocess_starts_a_new_work_session(flow):
    case_id = _import(flow)
    _wait_job(flow, case_id)
    first = next(e for e in _events(flow.root) if e["event"] == "work_session_start")

    assert flow.post(f"/api/cases/{case_id}/reprocess").status_code == 200
    _wait_job(flow, case_id)
    starts = [e for e in _events(flow.root) if e["event"] == "work_session_start"]
    assert [s["data"]["reason"] for s in starts] == ["import", "reprocess"]
    assert starts[1]["work_session_id"] != first["work_session_id"]
    ends = [e for e in _events(flow.root) if e["event"] == "work_session_end"]
    assert ends[0]["work_session_id"] == first["work_session_id"]
    assert ends[0]["data"]["reason"] == "switch"


def test_deleting_the_active_case_closes_its_work_session_first(flow):
    case_id = _import(flow)
    _wait_job(flow, case_id)
    work = next(e for e in _events(flow.root) if e["event"] == "work_session_start")["work_session_id"]

    assert flow.delete(f"/api/cases/{case_id}").status_code == 200
    events = _events(flow.root)
    end = next(e for e in events if e["event"] == "work_session_end")
    assert end["data"]["reason"] == "delete" and end["work_session_id"] == work
    state_event = next(e for e in events if e["event"] == "case_state")
    folder = flow.root / "traces" / "work" / work
    assert (folder / state_event["data"]["file"]).is_file()
    assert (folder / "artifacts" / "manifest.json").is_file()
    assert not (flow.root / "data/extracted/local" / case_id).exists()


def test_scan_and_series_confirmed_events_carry_no_identifiers(flow):
    case_id = _import(flow)
    _wait_job(flow, case_id)
    events = _events(flow.root)
    names = [e["event"] for e in events]
    assert "scan" in names and "series_confirmed" in names
    confirmed = next(e for e in events if e["event"] == "series_confirmed")
    assert set(confirmed["data"]) <= {"kernel_class", "contrast", "overridden", "series_count"}
    scan = next(e for e in events if e["event"] == "scan")
    assert set(scan["data"]) <= {"series_count", "study_count", "unreadable_files"}
