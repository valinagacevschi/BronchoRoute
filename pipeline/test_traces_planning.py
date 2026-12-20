# Changes: new; planning decisions are traced from the API routes (issue #5).
"""Lesion, node mark, RouteTarget and review events, tagged with the Work session."""

from __future__ import annotations

import json

import pytest

import repo_root

repo_root.ensure()

pytestmark = pytest.mark.server

from test_node_marks_report import _add_node, _lesion_ras  # noqa: E402
from test_p4a_workflow import _seed_through_step  # noqa: E402
from test_p4c_route_target import (  # noqa: E402,F401
    _set_clinician,
    client,
    fake_home,
    harness,
)


def _events(root):
    rows = []
    for path in sorted((root / "traces").glob("*.jsonl")):
        rows += [json.loads(row) for row in path.read_text().splitlines()]
    return rows


def _named(root, name):
    return [e for e in _events(root) if e["event"] == name]


def _work(client):
    client.post("/api/traces/app-session", json={})
    return client.post(
        "/api/traces/work-session", json={"case_id": "local-001", "reason": "reopen"}
    ).json()["work_session_id"]


def test_node_mark_and_route_decisions_are_traced(client, harness, fake_home):
    _set_clinician(client)
    _seed_through_step(client, harness, 6)
    work = _work(client)
    ras = _lesion_ras(harness)

    assert _add_node(client, ras, label="Station 11R").status_code == 200
    assert client.post("/api/cases/local-001/nodes/1/route").status_code == 200
    assert client.delete("/api/cases/local-001/nodes/1").status_code == 200

    root = harness["root"]
    added = _named(root, "node_mark_added")[0]
    assert added["data"] == {
        "id": 1, "ras": ras, "label": "Station 11R", "diameter_mm": 10.0, "source": "manual",
    }
    assert added["work_session_id"] == work and added["case_id"] == "local-001"
    target = _named(root, "route_target_set")[0]["data"]
    assert target["poi_kind"].startswith("node:")
    assert {"route_length_mm", "generation", "target_inside_airway"} <= set(target)
    assert _named(root, "node_mark_deleted")[0]["data"] == {"id": 1}


def test_lesion_and_route_target_decisions_are_traced(client, harness, fake_home):
    _set_clinician(client)
    _seed_through_step(client, harness, 6)
    _work(client)
    ras = _lesion_ras(harness)

    res = client.put("/api/cases/local-001/lesion", json={"ras_mm": ras, "diameter_mm": 9.0})
    assert res.status_code == 200, res.text
    assert client.delete("/api/cases/local-001/route-target").status_code == 200
    assert client.delete("/api/cases/local-001/lesion").status_code == 200

    root = harness["root"]
    confirmed = _named(root, "lesion_confirmed")[0]["data"]
    assert confirmed == {"ras": ras, "diameter_mm": 9.0}
    assert _named(root, "route_target_set"), "auto-picked RouteTarget is a decision too"
    assert _named(root, "route_target_cleared")
    assert _named(root, "lesion_cleared")


def test_planning_events_hold_no_clinician_name_and_need_a_work_session(client, harness, fake_home):
    client.put("/api/clinician", json={"role": "Radiologist Jane Doe", "initials": "J.D."})
    _seed_through_step(client, harness, 6)
    client.post("/api/traces/app-session", json={})
    ras = _lesion_ras(harness)

    assert _add_node(client, ras).status_code == 200
    assert not _named(harness["root"], "node_mark_added"), "no Work session, no event"

    _work(client)
    assert _add_node(client, ras, label="x").status_code in {200, 422}
    blob = json.dumps(_events(harness["root"]))
    assert "Jane" not in blob and "Radiologist" not in blob


def test_new_event_fields_survive_clean_data():
    from app import traces

    row = {"id": 1, "ras": [1, 2, 3], "label": "x", "diameter_mm": 8.0, "source": "manual", "junk": 1}
    assert "junk" not in traces.clean_data("node_mark_added", row)
    assert traces.clean_data("node_mark_changed", row)["source"] == "manual"
    target = {
        "ras": [1, 2, 3], "gap_mm": 0.5, "route_length_mm": 80.0, "generation": 4,
        "poi_kind": "lesion", "target_inside_airway": True,
    }
    assert traces.clean_data("route_target_set", target) == target
    note = {"text": "t", "panel": "endo", "position": [1, 2, 3], "station": 1.5, "length": 80.0}
    assert traces.clean_data("note", note) == note
    assert traces.clean_data("view_mode", {"view": "split", "x": 1}) == {"view": "split"}


def test_payload_auto_pick_traces_one_route_target_set(client, harness, fake_home):
    _set_clinician(client)
    _seed_through_step(client, harness, 6)
    _work(client)
    ras = _lesion_ras(harness)
    assert client.put("/api/cases/local-001/lesion", json={"ras_mm": ras, "diameter_mm": 9.0}).status_code == 200
    root = harness["root"]
    assert len(_named(root, "route_target_set")) == 1
    assert client.delete("/api/cases/local-001/route-target").status_code == 200

    assert client.get("/api/cases/local-001/payload").status_code == 200
    picked = _named(root, "route_target_set")
    assert len(picked) == 2 and "route_length_mm" in picked[1]["data"]
    assert client.get("/api/cases/local-001/payload").status_code == 200
    assert len(_named(root, "route_target_set")) == 2
