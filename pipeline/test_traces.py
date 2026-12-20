# Changes: new; sidecar usage-trace API tests (issue #5), one slice per test.
"""Usage traces through the sidecar HTTP API. Synthetic data only."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

import repo_root

repo_root.ensure()

pytestmark = pytest.mark.server

from app.server import app  # noqa: E402


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setattr("paths.PIPELINE", tmp_path)
    return tmp_path


@pytest.fixture
def client(root):
    return TestClient(app, base_url="http://127.0.0.1")


def _events(root):
    lines = []
    for path in sorted((root / "traces").glob("*.jsonl")):
        lines += [json.loads(row) for row in path.read_text().splitlines()]
    return lines


def test_app_session_start_writes_enveloped_event_to_daily_file(client, root):
    res = client.post("/api/traces/app-session", json={"app_version": "9.9.9"})
    assert res.status_code == 200
    app_session_id = res.json()["app_session_id"]

    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    assert [p.name for p in (root / "traces").glob("*.jsonl")] == [f"{today}.jsonl"]

    (event,) = _events(root)
    assert event["event"] == "app_session_start"
    assert event["app_session_id"] == app_session_id
    assert event["work_session_id"] is None
    assert event["case_id"] is None
    assert event["series_hash"] is None
    assert event["app_version"] == "9.9.9"
    assert event["seq"] == 1
    assert event["ts"].endswith("Z")


def test_posted_events_share_session_and_increase_in_seq(client, root):
    app_session_id = client.post("/api/traces/app-session", json={}).json()["app_session_id"]
    for panel in ("ct", "endoluminal"):
        res = client.post(
            "/api/traces/events",
            json={"event": "panel_switch", "data": {"panel": panel}},
        )
        assert res.status_code == 200

    events = _events(root)
    assert [e["event"] for e in events] == ["app_session_start", "panel_switch", "panel_switch"]
    assert [e["seq"] for e in events] == [1, 2, 3]
    assert {e["app_session_id"] for e in events} == {app_session_id}
    assert [e["data"].get("panel") for e in events[1:]] == ["ct", "endoluminal"]


def _make_case(root, monkeypatch, case_id, series_hash):
    monkeypatch.setattr("paths.LOCAL_CASES", root / "data/extracted/local")
    folder = root / "data/extracted/local" / case_id
    folder.mkdir(parents=True)
    (folder / "case.json").write_text(
        json.dumps({"id": case_id, "source": {"series_uid_sha256": series_hash}})
    )


def test_work_session_tags_later_events_with_case_and_series_hash(client, root, monkeypatch):
    _make_case(root, monkeypatch, "local-001", "abc123")
    client.post("/api/traces/app-session", json={})
    res = client.post(
        "/api/traces/work-session", json={"case_id": "local-001", "reason": "import"}
    )
    assert res.status_code == 200
    work_id = res.json()["work_session_id"]
    client.post("/api/traces/events", json={"event": "panel_switch", "data": {}})

    start, panel = _events(root)[1:]
    assert start["event"] == "work_session_start"
    assert start["data"]["reason"] == "import"
    for event in (start, panel):
        assert event["work_session_id"] == work_id
        assert event["case_id"] == "local-001"
        assert event["series_hash"] == "abc123"


def test_starting_another_work_session_ends_the_previous_one(client, root, monkeypatch):
    _make_case(root, monkeypatch, "local-001", "aaa")
    _make_case(root, monkeypatch, "local-002", "bbb")
    client.post("/api/traces/app-session", json={})
    first = client.post(
        "/api/traces/work-session", json={"case_id": "local-001", "reason": "import"}
    ).json()["work_session_id"]
    second = client.post(
        "/api/traces/work-session", json={"case_id": "local-002", "reason": "reopen"}
    ).json()["work_session_id"]

    names = [(e["event"], e["work_session_id"]) for e in _events(root)[1:]]
    assert names == [
        ("work_session_start", first),
        ("case_state", first),
        ("work_session_end", first),
        ("work_session_start", second),
    ]
    assert _events(root)[3]["data"]["reason"] == "switch"


def test_work_session_for_unknown_or_unsafe_case_is_404_and_writes_nothing(client, root):
    client.post("/api/traces/app-session", json={})
    for case_id in ("../../etc", "local-999"):
        res = client.post(
            "/api/traces/work-session", json={"case_id": case_id, "reason": "reopen"}
        )
        assert res.status_code == 404
    assert [e["event"] for e in _events(root)] == ["app_session_start"]


def test_work_session_end_closes_it_and_events_lose_case_tags(client, root, monkeypatch):
    _make_case(root, monkeypatch, "local-001", "abc")
    client.post("/api/traces/app-session", json={})
    work_id = client.post(
        "/api/traces/work-session", json={"case_id": "local-001", "reason": "import"}
    ).json()["work_session_id"]
    assert client.post("/api/traces/work-session/end", json={"reason": "delete"}).status_code == 200
    client.post("/api/traces/events", json={"event": "note", "data": {"text": "hi"}})

    _state, end, note = _events(root)[2:]
    assert (end["event"], end["data"], end["work_session_id"]) == (
        "work_session_end", {"reason": "delete"}, work_id,
    )
    assert end["case_id"] == "local-001"
    assert note["work_session_id"] is None and note["case_id"] is None


def test_recording_off_writes_nothing_and_back_on_resumes(client, root):
    client.post("/api/traces/app-session", json={})
    assert client.put("/api/settings", json={"record_traces": False}).status_code == 200
    client.post("/api/traces/events", json={"event": "panel_switch", "data": {}})
    names = [e["event"] for e in _events(root)]
    assert "panel_switch" not in names

    client.put("/api/settings", json={"record_traces": True})
    client.post("/api/traces/events", json={"event": "panel_switch", "data": {}})
    assert [e["event"] for e in _events(root)].count("panel_switch") == 1


def test_install_id_is_stable_uuid_on_every_event(client, root):
    client.post("/api/traces/app-session", json={})
    client.post("/api/traces/events", json={"event": "panel_switch", "data": {}})
    ids = {e["install_id"] for e in _events(root)}
    assert len(ids) == 1
    (install_id,) = ids
    assert uuid.UUID(install_id).version == 4

    client.post("/api/traces/app-session", json={})
    assert {e["install_id"] for e in _events(root)} == {install_id}


def test_oversize_event_is_dropped_and_counted_at_next_app_session(client, root):
    client.post("/api/traces/app-session", json={})
    res = client.post(
        "/api/traces/events",
        json={"event": "route_start_set", "data": {"ras": [1.5] * 30_000}},
    )
    assert res.status_code == 200
    assert [e["event"] for e in _events(root)] == ["app_session_start"]

    client.post("/api/traces/app-session", json={})
    assert _events(root)[-1]["data"]["write_failures"] == 1


def test_viewer_only_deployment_writes_nothing(client, root, monkeypatch):
    monkeypatch.setenv("LUNGNAV_VIEWER_ONLY", "1")
    client.post("/api/traces/app-session", json={})
    client.post("/api/traces/events", json={"event": "panel_switch", "data": {}})
    assert not (root / "traces").exists()
    assert not (root / "app_state").exists()


def _restart_sidecar():
    """Simulate a new process: module state is lost, files stay."""
    import importlib

    from app import traces

    importlib.reload(traces)


def test_sessions_left_open_by_a_crash_are_closed_at_next_launch(client, root, monkeypatch):
    _make_case(root, monkeypatch, "local-001", "abc")
    first_app = client.post("/api/traces/app-session", json={}).json()["app_session_id"]
    work = client.post(
        "/api/traces/work-session", json={"case_id": "local-001", "reason": "import"}
    ).json()["work_session_id"]

    _restart_sidecar()
    second_app = client.post("/api/traces/app-session", json={}).json()["app_session_id"]

    events = _events(root)
    work_end = next(e for e in events if e["event"] == "work_session_end")
    assert work_end["data"] == {"reason": "crash"}
    assert (work_end["work_session_id"], work_end["case_id"], work_end["app_session_id"]) == (
        work, "local-001", first_app,
    )
    app_end = next(e for e in events if e["event"] == "app_session_end")
    assert (app_end["data"], app_end["app_session_id"]) == ({"reason": "crash"}, first_app)
    assert events[-1]["event"] == "app_session_start"
    assert events[-1]["app_session_id"] == second_app


def test_clean_quit_is_not_reported_as_a_crash(client, root, monkeypatch):
    _make_case(root, monkeypatch, "local-001", "abc")
    client.post("/api/traces/app-session", json={})
    client.post("/api/traces/work-session", json={"case_id": "local-001", "reason": "import"})
    client.post("/api/traces/work-session/end", json={"reason": "quit"})
    client.post("/api/traces/app-session/end", json={})

    _restart_sidecar()
    client.post("/api/traces/app-session", json={})
    assert "crash" not in json.dumps(_events(root))


def test_write_failures_survive_a_restart_and_are_reported_once(client, root):
    client.post("/api/traces/app-session", json={})
    client.post(
        "/api/traces/events",
        json={"event": "route_start_set", "data": {"ras": [1.5] * 30_000}},
    )

    _restart_sidecar()
    client.post("/api/traces/app-session", json={})
    assert _events(root)[-1]["data"]["write_failures"] == 1

    _restart_sidecar()
    client.post("/api/traces/app-session", json={})
    assert _events(root)[-1]["data"]["write_failures"] == 0


def test_event_data_keeps_only_documented_fields(client, root):
    client.post("/api/traces/app-session", json={})
    res = client.post(
        "/api/traces/events",
        json={
            "event": "image_saved",
            "data": {
                "file_name": "view.png",
                "view": "endoluminal",
                "size_bytes": 1234,
                "path": "/Users/someone/Downloads/view.png",
                "study_uid": "1.2.840.113619",
                "patient_name": "Jane Doe",
                "nested": {"folder_label": "CHEST 2024"},
            },
        },
    )
    assert res.status_code == 200
    saved = _events(root)[-1]["data"]
    assert saved == {"file_name": "view.png", "view": "endoluminal", "size_bytes": 1234}
    blob = json.dumps(_events(root))
    for leaked in ("/Users/someone", "1.2.840", "Jane", "CHEST 2024"):
        assert leaked not in blob


def test_unknown_event_name_is_rejected_and_not_written(client, root):
    client.post("/api/traces/app-session", json={})
    res = client.post("/api/traces/events", json={"event": "made_up", "data": {}})
    assert res.status_code == 422
    # Server-owned events cannot be forged by the renderer.
    res = client.post("/api/traces/events", json={"event": "work_session_start", "data": {}})
    assert res.status_code == 422
    assert [e["event"] for e in _events(root)] == ["app_session_start"]


def test_note_text_is_stored_verbatim_with_context(client, root):
    client.post("/api/traces/app-session", json={})
    client.post(
        "/api/traces/events",
        json={"event": "note", "data": {"text": "  odd branch, check <b>this</b>\n", "panel": "endoluminal"}},
    )
    data = _events(root)[-1]["data"]
    assert data["text"] == "  odd branch, check <b>this</b>\n"
    assert data["panel"] == "endoluminal"


CASE_RECORD = {
    "id": "local-001",
    "source": {
        "series_uid_sha256": "abc",
        "series_uid": "1.2.840.99",
        "path": "/Users/someone/Archive/CHEST",
        "series_description": "CHEST W CONTRAST",
        "study_date": "20240101",
    },
    "lesion": {"ras": [1.0, 2.0, 3.0], "diameter_mm": 8.5, "confirmed_by": "Radiologist Jane Doe, J.D."},
    "route_target": {"ras": [1.0, 2.0, 2.0], "gap_mm": 1.0},
    "route_start": {"ras": [0.0, 0.0, 0.0]},
    "node_marks": [{"id": 1, "ras": [4, 5, 6], "label": "4R"}],
    "candidates": [{"ras": [7, 8, 9], "score": 0.9, "mask_path": "/tmp/m.nii.gz"}],
    "bridge_evidence": {"b1": {"air_fraction": 0.8}},
    "bridge_decisions": {"b1": {"decision": "confirm", "clinician": "Pulmonologist X, C.D.", "at": "2026-01-01"}},
    "corrections": [{"kind": "add", "clinician": "Radiologist Jane Doe, J.D."}],
    "review_signoff": {"state": "signed", "reviewer": "Radiologist Jane Doe, J.D."},
    "walkthrough": {"value": "ok"},
    "versions": [{"n": 1, "frozen": False, "changes": ["x"], "artifacts": {"a": {"path": "/Users/someone/a.nii.gz"}}}],
    "patient_name": "Jane Doe",
    "import_processing": {"folder_label": "CHEST 2024"},
}


def _case_with_record(root, monkeypatch):
    _make_case(root, monkeypatch, "local-001", "abc")
    (root / "data/extracted/local/local-001/case.json").write_text(json.dumps(CASE_RECORD))


def _start_and_end(client, reason="quit"):
    client.post("/api/traces/app-session", json={})
    work = client.post(
        "/api/traces/work-session", json={"case_id": "local-001", "reason": "reopen"}
    ).json()["work_session_id"]
    client.post("/api/traces/work-session/end", json={"reason": reason})
    return work


def test_case_state_is_written_at_work_session_end_from_an_allow_list(client, root, monkeypatch):
    _case_with_record(root, monkeypatch)
    work = _start_and_end(client)

    events = _events(root)
    assert [e["event"] for e in events[-2:]] == ["case_state", "work_session_end"]
    ref = events[-2]["data"]
    state_file = root / "traces" / "work" / work / ref["file"]
    assert ref["file"] == "case_state.json"
    assert state_file.stat().st_size == ref["size_bytes"]

    state = json.loads(state_file.read_text())
    assert state["lesion"]["diameter_mm"] == 8.5
    assert state["route_target"]["gap_mm"] == 1.0
    assert state["node_marks"] == [{"id": 1, "ras": [4, 5, 6], "label": "4R"}]
    assert state["bridge_decisions"]["b1"]["decision"] == "confirm"
    assert state["walkthrough"] == {"value": "ok"}
    assert state["versions"][0]["n"] == 1
    assert "source" not in state and "patient_name" not in state and "import_processing" not in state


def test_case_state_holds_no_identifiers_and_clinicians_are_initials_only(client, root, monkeypatch):
    _case_with_record(root, monkeypatch)
    work = _start_and_end(client)
    blob = (root / "traces" / "work" / work / "case_state.json").read_text()
    for leaked in ("/Users/someone", "/tmp/m.nii", "1.2.840", "Jane", "Doe", "Radiologist",
                   "Pulmonologist", "CHEST", "20240101"):
        assert leaked not in blob
    state = json.loads(blob)
    assert state["lesion"]["confirmed_by"] == "J.D."
    assert state["bridge_decisions"]["b1"]["clinician"] == "C.D."
    assert state["review_signoff"]["reviewer"] == "J.D."


def test_deleting_the_case_leaves_traces_and_case_state_intact(client, root, monkeypatch):
    _case_with_record(root, monkeypatch)
    work = _start_and_end(client, reason="delete")
    import shutil
    shutil.rmtree(root / "data/extracted/local/local-001")

    assert (root / "traces" / "work" / work / "case_state.json").is_file()
    assert any(e["event"] == "case_state" for e in _events(root))


@pytest.fixture
def downloads(tmp_path, monkeypatch):
    from pathlib import Path

    home = tmp_path / "fake_home"
    (home / "Downloads").mkdir(parents=True)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    return home / "Downloads"


def _export(client):
    return client.post("/api/traces/export")


def test_size_endpoint_counts_trace_bytes(client, root):
    assert client.get("/api/traces/size").json() == {"bytes": 0}
    client.post("/api/traces/app-session", json={})
    total = sum(p.stat().st_size for p in (root / "traces").rglob("*") if p.is_file())
    assert client.get("/api/traces/size").json()["bytes"] == total > 0


def test_export_zips_traces_with_a_manifest_into_downloads(client, root, downloads, monkeypatch):
    import zipfile

    _make_case(root, monkeypatch, "local-001", "abc")
    client.post("/api/traces/app-session", json={"app_version": "1.2.3"})
    client.post("/api/traces/work-session", json={"case_id": "local-001", "reason": "import"})
    client.post("/api/traces/events", json={"event": "panel_switch", "data": {"panel": "ct"}})
    client.post("/api/traces/work-session/end", json={"reason": "switch"})

    res = _export(client)
    assert res.status_code == 200
    name = res.json()["file_name"]
    assert name.startswith("bronchoroute-traces-") and name.endswith(".zip")
    archive = zipfile.ZipFile(downloads / name)
    names = archive.namelist()
    assert "manifest.json" in names
    assert any(n.startswith("traces/") and n.endswith(".jsonl") for n in names)
    assert any(n.endswith("case_state.json") for n in names)

    manifest = json.loads(archive.read("manifest.json"))
    assert manifest["app_version"] == "1.2.3"
    assert manifest["install_id"] == _events(root)[0]["install_id"]
    assert manifest["event_counts"]["panel_switch"] == 1
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    assert manifest["date_range"] == {"first": day, "last": day}
    assert "pipeline_version" in manifest


def test_export_never_overwrites_and_is_recorded_as_an_event(client, root, downloads):
    client.post("/api/traces/app-session", json={})
    names = {_export(client).json()["file_name"] for _ in range(3)}
    assert len(names) == 3
    assert len(list(downloads.glob("*.zip"))) == 3
    assert [e["event"] for e in _events(root)].count("trace_export") == 3


def test_export_works_with_recording_off_and_adds_no_event(client, root, downloads):
    client.post("/api/traces/app-session", json={})
    client.put("/api/settings", json={"record_traces": False})
    before = len(_events(root))
    res = _export(client)
    assert res.status_code == 200
    assert len(_events(root)) == before


def test_mid_session_export_writes_case_state_before_the_export_event(
    client, root, downloads, monkeypatch
):
    import zipfile

    _make_case(root, monkeypatch, "local-001", "abc")
    client.post("/api/traces/app-session", json={})
    work = client.post(
        "/api/traces/work-session", json={"case_id": "local-001", "reason": "import"}
    ).json()["work_session_id"]
    client.post("/api/traces/events", json={"event": "panel_switch", "data": {"panel": "ct"}})

    name = _export(client).json()["file_name"]
    archive = zipfile.ZipFile(downloads / name)
    assert f"traces/work/{work}/case_state.json" in archive.namelist()
    names = [e["event"] for e in _events(root)]
    assert names.index("case_state") < names.index("trace_export")
    assert "work_session_end" not in names
    assert json.loads(archive.read("manifest.json"))["event_counts"]["case_state"] == 1


def test_export_with_no_traces_is_an_error_not_an_empty_zip(client, root, downloads):
    res = _export(client)
    assert res.status_code == 404
    assert not list(downloads.glob("*.zip"))


def test_graceful_sidecar_shutdown_records_a_clean_quit(root, monkeypatch):
    _make_case(root, monkeypatch, "local-001", "abc")
    with TestClient(app, base_url="http://127.0.0.1") as live:
        live.post("/api/traces/app-session", json={})
        live.post("/api/traces/work-session", json={"case_id": "local-001", "reason": "reopen"})

    events = _events(root)
    assert [e["event"] for e in events[-3:]] == ["case_state", "work_session_end", "app_session_end"]
    assert events[-2]["data"] == {"reason": "quit"} == events[-1]["data"]

    _restart_sidecar()
    client2 = TestClient(app, base_url="http://127.0.0.1")
    client2.post("/api/traces/app-session", json={})
    assert "crash" not in json.dumps(_events(root))


def test_reopening_the_case_already_being_worked_keeps_its_work_session(client, root, monkeypatch):
    _make_case(root, monkeypatch, "local-001", "abc")
    client.post("/api/traces/app-session", json={})
    first = client.post(
        "/api/traces/work-session", json={"case_id": "local-001", "reason": "import"}
    ).json()["work_session_id"]
    again = client.post(
        "/api/traces/work-session", json={"case_id": "local-001", "reason": "reopen"}
    ).json()["work_session_id"]
    assert again == first
    assert [e["event"] for e in _events(root)].count("work_session_start") == 1

    # A reprocess of the same Case is a new run and always starts a new session.
    third = client.post(
        "/api/traces/work-session", json={"case_id": "local-001", "reason": "reprocess"}
    ).json()["work_session_id"]
    assert third != first


def test_app_session_start_records_only_the_clinician_initials(client, root):
    client.put("/api/settings", json={"initials": "A.B.", "role": "Radiologist Jane Doe"})
    client.post("/api/traces/app-session", json={})
    start = _events(root)[-1]
    assert start["data"]["clinician_initials"] == "A.B."
    blob = json.dumps(_events(root))
    assert "Jane" not in blob and "Radiologist" not in blob


def test_sidecar_shutdown_without_an_app_session_writes_nothing(root):
    _restart_sidecar()
    with TestClient(app, base_url="http://127.0.0.1"):
        pass
    assert _events(root) == []
