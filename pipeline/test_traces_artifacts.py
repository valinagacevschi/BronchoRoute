# Changes: new; artifact bundle copied at job success (issue #5), via the job API.
"""Artifact bundle tests. Synthetic tree from the p4a harness; no patient data."""

from __future__ import annotations

import hashlib
import json
import time

import nibabel as nib
import pytest

import repo_root

repo_root.ensure()

pytestmark = pytest.mark.server

from app.jobs import set_job_launcher  # noqa: E402
from test_p4a_workflow import (  # noqa: E402,F401
    _seed_through_step,
    _set_clinician,
    client,
    harness,
)


def _events(root):
    rows = []
    for path in sorted((root / "traces").glob("*.jsonl")):
        rows += [json.loads(row) for row in path.read_text().splitlines()]
    return rows


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _decorate_tree(harness):
    """Add the files a real job leaves, including ones that must stay out."""
    ts, local = harness["ts"], harness["local"]
    img = nib.load(harness["ts"] / "airways.nii.gz")
    header = img.header.copy()
    header["descrip"] = b"PATIENT JANE DOE 1960"
    header["aux_file"] = b"scanner-aux"
    header["intent_name"] = b"ids-123"
    header["db_name"] = b"hospital-db"
    nib.save(nib.Nifti1Image(img.get_fdata().astype("uint8"), img.affine, header), ts / "airways.nii.gz")
    (local / "web").mkdir(exist_ok=True)
    (local / "web" / "scene.json").write_text(json.dumps({"layers": ["airways"]}))
    (local / "web" / "airways.bin").write_bytes(b"\x00mesh")
    (ts / "nodule_instances.json").write_text(json.dumps({"instances": []}))
    (ts / "ct_crop.bin").write_bytes(b"CT PIXELS")
    (ts / "ct_crop.json").write_text("{}")
    (ts / "masks_crop.bin").write_bytes(b"MASK CACHE")
    (ts / "masks_crop.json").write_text("{}")
    (ts / "job.json").write_text(json.dumps({"case_id": "local-001", "status": "succeeded"}))


def _run_job(client, harness):
    def fake_launcher(cmd, cwd):
        class Proc:
            pid = 515151
            stdout = iter(["ok\n"])

            def wait(self, timeout=None):
                return 0

        return Proc()

    set_job_launcher(fake_launcher)
    assert client.post("/api/cases/local-001/segment").status_code == 200
    for _ in range(100):
        latest = client.get("/api/cases/local-001/jobs/latest").json()
        if latest["status"] in {"succeeded", "failed"}:
            return latest
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def _start_work(client):
    client.post("/api/traces/app-session", json={})
    return client.post(
        "/api/traces/work-session", json={"case_id": "local-001", "reason": "reprocess"}
    ).json()["work_session_id"]


def _prepare(client, harness):
    _set_clinician(client)
    _seed_through_step(client, harness, 3)
    _decorate_tree(harness)


def test_job_success_copies_constructed_artifacts_with_manifest(client, harness):
    _prepare(client, harness)
    work = _start_work(client)
    assert _run_job(client, harness)["status"] == "succeeded"

    folder = harness["root"] / "traces" / "work" / work / "artifacts"
    manifest = json.loads((folder / "manifest.json").read_text())
    listed = {row["file"]: row for row in manifest["files"]}
    assert "web/scene.json" in listed and "web/airways.bin" in listed
    assert "masks/airways.nii.gz" in listed and "masks/lobes.nii.gz" in listed
    assert "graphs/local-001_graph.json" in listed
    assert "nodules/nodule_instances.json" in listed
    assert "meta/job.json" in listed
    for row in listed.values():
        copied = folder / row["file"]
        assert copied.stat().st_size == row["size_bytes"]
        assert _sha(copied) == row["sha256"]
    assert [e["event"] for e in _events(harness["root"]) if e["event"] == "artifacts_saved"]


def test_ct_and_crop_caches_are_never_copied(client, harness):
    _prepare(client, harness)
    work = _start_work(client)
    _run_job(client, harness)

    folder = harness["root"] / "traces" / "work" / work / "artifacts"
    names = [str(p.relative_to(folder)) for p in folder.rglob("*") if p.is_file()]
    assert names, "bundle is empty"
    for name in names:
        assert "_CT" not in name and "ct_crop" not in name and "masks_crop" not in name
    blob = b"".join(p.read_bytes() for p in folder.rglob("*") if p.is_file())
    assert b"CT PIXELS" not in blob and b"MASK CACHE" not in blob


def test_mask_header_text_fields_are_blanked_but_geometry_kept(client, harness):
    _prepare(client, harness)
    original = nib.load(harness["ts"] / "airways.nii.gz")
    work = _start_work(client)
    _run_job(client, harness)

    copied = nib.load(harness["root"] / "traces" / "work" / work / "artifacts" / "masks" / "airways.nii.gz")
    for field in ("descrip", "aux_file", "intent_name", "db_name"):
        assert bytes(copied.header[field]).strip(b"\x00") == b""
    assert copied.shape == original.shape
    assert (copied.affine == original.affine).all()
    assert (copied.get_fdata() == original.get_fdata()).all()


def test_metadata_json_is_scrubbed_of_paths(client, harness):
    _prepare(client, harness)
    (harness["ts"] / "lobes" / "run.json").write_text(
        json.dumps({"ct": {"path": "/Users/someone/CT.nii.gz", "size": 5}, "device": "cpu"})
    )
    work = _start_work(client)
    _run_job(client, harness)

    folder = harness["root"] / "traces" / "work" / work / "artifacts"
    blob = "".join(p.read_text() for p in folder.rglob("*.json"))
    assert "/Users/someone" not in blob
    assert '"device": "cpu"' in blob or '"device":"cpu"' in blob


def test_keep_artifacts_off_saves_only_case_state(client, harness):
    _prepare(client, harness)
    assert client.put("/api/settings", json={"keep_trace_artifacts": False}).status_code == 200
    work = _start_work(client)
    _run_job(client, harness)
    client.post("/api/traces/work-session/end", json={"reason": "switch"})

    folder = harness["root"] / "traces" / "work" / work
    assert not (folder / "artifacts").exists()
    assert (folder / "case_state.json").is_file()
    assert "artifacts_saved" not in [e["event"] for e in _events(harness["root"])]


def test_job_without_an_open_work_session_copies_nothing(client, harness):
    _prepare(client, harness)
    _run_job(client, harness)
    assert not (harness["root"] / "traces" / "work").exists()


def test_a_second_run_gets_its_own_bundle(client, harness):
    _prepare(client, harness)
    first = _start_work(client)
    _run_job(client, harness)
    second = client.post(
        "/api/traces/work-session", json={"case_id": "local-001", "reason": "reprocess"}
    ).json()["work_session_id"]
    _run_job(client, harness)

    work = harness["root"] / "traces" / "work"
    assert (work / first / "artifacts" / "manifest.json").is_file()
    assert (work / second / "artifacts" / "manifest.json").is_file()
    assert first != second


def _jpeg_data_url(color=(200, 30, 30)):
    import base64
    from io import BytesIO

    from PIL import Image

    buf = BytesIO()
    Image.new("RGB", (64, 48), color).save(buf, "JPEG")
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def _capture(**extra):
    return {
        "view": "inside", "simulated": True, "station": 12.5, "length": 80.0,
        "endpoint": [1.0, 2.0, 3.0], "image": _jpeg_data_url(), **extra,
    }


def test_snapshot_is_saved_as_a_jpeg_file_and_referenced_by_relative_path(client, harness):
    _set_clinician(client)
    work = _start_work(client)
    res = client.post("/api/cases/local-001/snapshots", json=_capture())
    assert res.status_code == 201
    number = res.json()["id"]

    added = [e for e in _events(harness["root"]) if e["event"] == "snapshot_added"]
    assert len(added) == 1
    data = added[0]["data"]
    assert data["view"] == "inside" and data["simulated"] is True
    assert data["position"] == 12.5 and data["endpoint"] == [1.0, 2.0, 3.0]
    folder = harness["root"] / "traces" / "work" / work
    image = folder / data["file"]
    assert not data["file"].startswith("/") and ".." not in data["file"]
    assert image.read_bytes()[:3] == b"\xff\xd8\xff"
    assert image.stat().st_size == data["size_bytes"]
    assert _sha(image) == data["sha256"]
    assert data["index"] == 1 and data["file"] == "snapshots/0001.jpg"
    assert data["length"] == 80.0 and "snapshot_id" not in data
    assert number >= 1
    assert "base64" not in json.dumps(added[0])


def test_removed_snapshot_keeps_its_image_and_records_the_removal(client, harness):
    _set_clinician(client)
    work = _start_work(client)
    number = client.post("/api/cases/local-001/snapshots", json=_capture()).json()["id"]
    assert client.delete(f"/api/cases/local-001/snapshots/{number}").status_code in {200, 204}

    events = _events(harness["root"])
    added = next(e for e in events if e["event"] == "snapshot_added")["data"]
    removed = next(e for e in events if e["event"] == "snapshot_removed")["data"]
    assert removed["file"] == added["file"]
    assert (harness["root"] / "traces" / "work" / work / removed["file"]).is_file()


def test_snapshot_indexes_are_session_local_and_sequential(client, harness):
    _set_clinician(client)
    first = _start_work(client)
    ids = [client.post("/api/cases/local-001/snapshots", json=_capture()).json()["id"] for _ in range(2)]
    added = [e["data"] for e in _events(harness["root"]) if e["event"] == "snapshot_added"]
    assert [a["index"] for a in added] == [1, 2]
    assert [a["file"] for a in added] == ["snapshots/0001.jpg", "snapshots/0002.jpg"]

    client.post("/api/traces/work-session/end", json={"reason": "switch"})
    second = client.post(
        "/api/traces/work-session", json={"case_id": "local-001", "reason": "reopen"}
    ).json()["work_session_id"]
    assert second != first
    client.post("/api/cases/local-001/snapshots", json=_capture())
    newest = [e["data"] for e in _events(harness["root"]) if e["event"] == "snapshot_added"][-1]
    assert newest["index"] == 1, "sqlite ids from earlier sessions must not leak"

    # Removing a snapshot captured in an earlier session gets a fresh index and its image.
    assert client.delete(f"/api/cases/local-001/snapshots/{ids[0]}").status_code in {200, 204}
    removed = [e["data"] for e in _events(harness["root"]) if e["event"] == "snapshot_removed"][-1]
    assert removed == {"index": 2, "file": "snapshots/0002.jpg"}
    assert (harness["root"] / "traces" / "work" / second / removed["file"]).is_file()


def test_same_snapshot_number_for_two_cases_gets_its_own_index_and_file(client, harness):
    """Snapshot numbers are per-Case rowids, so number 1 exists for every Case."""
    import base64

    from app import traces, trace_snapshots
    from app.report_snapshots import Capture

    _set_clinician(client)
    work = _start_work(client)
    first, second = _jpeg_data_url((200, 30, 30)), _jpeg_data_url((30, 30, 200))
    assert client.post("/api/cases/local-001/snapshots", json=_capture(image=first)).status_code == 201

    # Another Case becomes active inside the same Work session (state set directly).
    traces.STATE["case_id"] = "local-002"
    image = base64.b64decode(second.split(",", 1)[1])
    trace_snapshots.snapshot_added("local-002", 1, image, Capture(**_capture(image=second)))

    added = [e["data"] for e in _events(harness["root"]) if e["event"] == "snapshot_added"]
    assert len(added) == 2
    assert added[0]["index"] != added[1]["index"] and added[0]["file"] != added[1]["file"]
    folder = harness["root"] / "traces" / "work" / work
    for data in added:
        assert _sha(folder / data["file"]) == data["sha256"]
    assert (folder / added[1]["file"]).read_bytes() == image


def test_snapshots_write_nothing_without_a_work_session_or_with_recording_off(client, harness):
    _set_clinician(client)
    client.post("/api/traces/app-session", json={})
    client.post("/api/cases/local-001/snapshots", json=_capture())
    assert not (harness["root"] / "traces" / "work").exists()

    client.post(
        "/api/traces/work-session", json={"case_id": "local-001", "reason": "reopen"}
    )
    client.put("/api/settings", json={"record_traces": False})
    client.post("/api/cases/local-001/snapshots", json=_capture())
    assert not any(e["event"] == "snapshot_added" for e in _events(harness["root"]))
