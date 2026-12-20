# Changes: new; N note dialog and Settings trace controls in the viewer (issue #5).
from __future__ import annotations

import json
import os
import socket
import subprocess
import time
import urllib.request
from pathlib import Path

import pytest

from test_anatomical_shared_trail_playwright import _scene_assets
from test_app_server import _stamp_pipeline_version, _write_case_tree
from test_viewer_v2_playwright import _playwright_or_skip

@pytest.fixture(scope="module")
def tmp_pipeline(tmp_path_factory):
    root = tmp_path_factory.mktemp("traces_ui_pipeline")
    written = _write_case_tree(root)
    _stamp_pipeline_version(written["case"])
    _scene_assets(root)
    return root


@pytest.fixture(scope="module")
def server(tmp_pipeline):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    home = tmp_pipeline / "fake_home"
    home.mkdir()
    env = {**os.environ, "HOME": str(home), "LUNGNAV_PIPELINE_ROOT": str(tmp_pipeline)}
    env.pop("PYTHONPATH", None)
    proc = subprocess.Popen(
        ["uv", "run", "python", "app_server.py", "--port", str(port)],
        cwd=Path(__file__).resolve().parent,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(200):
            assert proc.poll() is None, "server exited before readiness"
            try:
                with urllib.request.urlopen(f"{base}/api/cases", timeout=1):
                    break
            except OSError:
                time.sleep(0.1)
        else:
            pytest.fail("server did not start")
        yield base
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def _events(root):
    rows = []
    for path in sorted((root / "traces").glob("*.jsonl")):
        rows += [json.loads(row) for row in path.read_text().splitlines()]
    return rows


def _put_settings(base, patch):
    request = urllib.request.Request(
        f"{base}/api/settings", data=json.dumps(patch).encode(),
        headers={"Content-Type": "application/json"}, method="PUT",
    )
    with urllib.request.urlopen(request, timeout=5):
        pass


def _open_viewer(playwright, base, *, bridge=None):
    browser = playwright.chromium.launch()
    page = browser.new_page(viewport={"width": 1440, "height": 868})
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    if bridge:
        page.add_init_script(bridge)
    page.goto(f"{base}/?case=local-001&variant=topology&debug=1")
    page.wait_for_function(
        "() => document.querySelector('#topo-angle') || document.body.innerText.includes('Could not load')",
        timeout=120_000,
    )
    assert "Could not load" not in page.locator("body").inner_text()
    return browser, page, errors


def _notes(root):
    return [e for e in _events(root) if e["event"] == "note"]


def test_n_opens_the_note_dialog_and_ctrl_enter_saves_it(server, tmp_pipeline):
    _put_settings(server, {"record_traces": True})
    with _playwright_or_skip()() as playwright:
        browser, page, errors = _open_viewer(playwright, server)
        before = len(_notes(tmp_pipeline))
        page.keyboard.press("n")
        dialog = page.locator("#note-dialog")
        dialog.wait_for(state="visible")
        assert page.locator("#note-off").is_hidden()
        page.locator("#note-text").fill("branch looks narrow here")
        page.keyboard.press("Control+Enter")
        dialog.wait_for(state="hidden")
        for _ in range(50):
            if len(_notes(tmp_pipeline)) > before:
                break
            time.sleep(0.1)
        note = _notes(tmp_pipeline)[-1]
        assert note["data"]["text"] == "branch looks narrow here"
        assert note["data"]["panel"] == "topology"
        assert note["case_id"] == "local-001" and note["work_session_id"]
        assert not errors, errors
        browser.close()


def test_escape_and_empty_notes_write_nothing(server, tmp_pipeline):
    with _playwright_or_skip()() as playwright:
        browser, page, _errors = _open_viewer(playwright, server)
        before = len(_notes(tmp_pipeline))
        page.keyboard.press("n")
        page.locator("#note-dialog").wait_for(state="visible")
        page.locator("#note-text").fill("will be cancelled")
        page.keyboard.press("Escape")
        page.locator("#note-dialog").wait_for(state="hidden")
        page.keyboard.press("n")
        page.locator("#note-dialog").wait_for(state="visible")
        page.locator("#note-text").fill("   \n ")
        page.keyboard.press("Control+Enter")
        page.locator("#note-dialog").wait_for(state="hidden")
        time.sleep(0.5)
        assert len(_notes(tmp_pipeline)) == before
        browser.close()


def test_n_is_ignored_while_typing_or_when_another_dialog_is_open(server):
    with _playwright_or_skip()() as playwright:
        browser, page, _errors = _open_viewer(playwright, server)
        page.locator("#settings-open").click()
        page.locator("#settings-dialog").wait_for(state="visible")
        page.locator("#settings-role").fill("")
        page.locator("#settings-role").focus()
        page.keyboard.press("n")
        assert page.locator("#note-dialog").is_hidden()
        assert page.locator("#settings-role").input_value() == "n"
        page.locator("#settings-cancel").click()
        browser.close()


def test_note_dialog_says_traces_are_off_and_writes_nothing(server, tmp_pipeline):
    _put_settings(server, {"record_traces": False})
    try:
        with _playwright_or_skip()() as playwright:
            browser, page, _errors = _open_viewer(playwright, server)
            before = len(_notes(tmp_pipeline))
            page.keyboard.press("n")
            page.locator("#note-dialog").wait_for(state="visible")
            page.locator("#note-off").wait_for(state="visible")
            assert page.locator("#note-off").inner_text() == "Traces are off"
            assert page.locator("#note-save").is_disabled()
            page.keyboard.press("Escape")
            time.sleep(0.3)
            assert len(_notes(tmp_pipeline)) == before
            browser.close()
    finally:
        _put_settings(server, {"record_traces": True})


def test_n_is_forwarded_from_the_endoluminal_iframe(server):
    with _playwright_or_skip()() as playwright:
        browser, page, _errors = _open_viewer(playwright, server)
        page.evaluate("window.setVariant(1)")
        page.wait_for_function(
            "() => document.getElementById('endo3d-frame').dataset.ready === 'yes'", timeout=60_000
        )
        frame = page.frame_locator("#endo3d-frame").locator("body")
        frame.press("n")
        page.locator("#note-dialog").wait_for(state="visible", timeout=10_000)
        browser.close()


def test_settings_trace_controls_save_and_show_size(server, tmp_pipeline):
    _put_settings(server, {"record_traces": True, "keep_trace_artifacts": True})
    with _playwright_or_skip()() as playwright:
        browser, page, _errors = _open_viewer(playwright, server)
        page.locator("#settings-open").click()
        page.locator("#settings-dialog").wait_for(state="visible")
        recording = page.locator("#settings-traces")
        artifacts = page.locator("#settings-trace-artifacts")
        page.wait_for_function("() => !document.getElementById('settings-save').disabled")
        assert recording.is_checked() and artifacts.is_checked()
        assert page.locator("label:has(#settings-traces)").inner_text().strip() == "Record usage traces"
        assert (
            page.locator("label:has(#settings-trace-artifacts)").inner_text().strip()
            == "Keep 3D artifacts with traces"
        )
        page.wait_for_function(
            "() => /Traces size: \\d/.test(document.getElementById('settings-traces-size').textContent)"
        )
        artifacts.uncheck()
        recording.uncheck()
        page.locator("#settings-save").click()
        page.locator("#settings-dialog").wait_for(state="hidden")
        with urllib.request.urlopen(f"{server}/api/settings", timeout=5) as res:
            saved = json.load(res)
        assert saved["record_traces"] is False and saved["keep_trace_artifacts"] is False
        toggles = [e for e in _events(tmp_pipeline) if e["event"] == "trace_toggle"]
        assert toggles and toggles[-1]["data"]["enabled"] is False
        _put_settings(server, {"record_traces": True, "keep_trace_artifacts": True})
        browser.close()


def test_export_button_is_visible_in_settings(server):
    with _playwright_or_skip()() as playwright:
        browser, page, _errors = _open_viewer(playwright, server)
        page.locator("#settings-open").click()
        page.locator("#settings-dialog").wait_for(state="visible")
        assert page.locator("#settings-export-traces").is_visible()
        assert page.locator("#settings-export-warning").is_visible()
        browser.close()


def test_export_button_sits_bottom_right_and_reports_the_result(server):
    with _playwright_or_skip()() as playwright:
        browser, page, _errors = _open_viewer(playwright, server)
        page.locator("#settings-open").click()
        page.locator("#settings-dialog").wait_for(state="visible")
        calls = []

        def answer(route):
            calls.append(1)
            if len(calls) == 1:
                route.fulfill(status=200, content_type="application/json", body=json.dumps(
                    {"file_name": "bronchoroute-traces-20261220-101500.zip", "size_bytes": 9}))
            else:
                route.fulfill(status=404, content_type="application/json",
                              body=json.dumps({"detail": "no traces recorded yet"}))

        page.route("**/api/traces/export", answer)
        export = page.locator("#settings-export-traces")
        export.wait_for(state="visible")
        assert export.inner_text() == "Export traces"
        assert "identifying" in page.locator("#settings-export-warning").inner_text()
        save = page.locator("#settings-save").bounding_box()
        cancel = page.locator("#settings-cancel").bounding_box()
        button = export.bounding_box()
        assert save["x"] < cancel["x"] < button["x"]
        assert abs((button["y"] + button["height"]) - (save["y"] + save["height"])) < 4
        form = page.locator("#settings-form").bounding_box()
        assert button["x"] + button["width"] > form["x"] + form["width"] - 40

        export.click()
        status = page.locator("#settings-export-status")
        page.wait_for_function(
            "() => document.getElementById('settings-export-status').textContent.includes('bronchoroute-traces-')"
        )
        assert "bronchoroute-traces-20261220-101500.zip" in status.inner_text()
        assert len(calls) == 1

        export.click()
        page.wait_for_function(
            "() => document.getElementById('settings-export-status').textContent.includes('No traces')"
        )
        assert page.locator("#settings-dialog").is_visible()
        browser.close()


def test_about_dialog_has_no_export_button(server):
    with _playwright_or_skip()() as playwright:
        browser, page, _errors = _open_viewer(playwright, server)
        page.locator("#about-open").click()
        page.locator("#about-dialog").wait_for(state="visible")
        assert page.locator("#about-dialog button", has_text="Export").count() == 0
        browser.close()


def test_opening_a_case_starts_a_reopen_work_session_once(server, tmp_pipeline):
    with _playwright_or_skip()() as playwright:
        browser, page, _errors = _open_viewer(playwright, server)
        page.reload()
        page.wait_for_function("() => document.querySelector('#topo-angle')", timeout=120_000)
        time.sleep(0.5)
        starts = [e for e in _events(tmp_pipeline) if e["event"] == "work_session_start"]
        assert starts and starts[-1]["data"]["reason"] == "reopen"
        assert len({s["work_session_id"] for s in starts}) == len(starts)
        browser.close()


def _named(root, name):
    return [e for e in _events(root) if e["event"] == name]


def _wait_for_count(root, name, count, seconds=5):
    for _ in range(int(seconds * 10)):
        if len(_named(root, name)) >= count:
            break
        time.sleep(0.1)
    return _named(root, name)


def _open_endoluminal(page):
    page.evaluate("window.setVariant(1)")
    page.wait_for_function(
        "() => document.getElementById('endo3d-frame').dataset.ready === 'yes'", timeout=60_000
    )
    return page.frame_locator("#endo3d-frame").locator("body")


def test_variant_defaults_are_not_overlay_toggles_but_the_e_key_is(server, tmp_pipeline):
    _put_settings(server, {"record_traces": True})
    with _playwright_or_skip()() as playwright:
        browser, page, errors = _open_viewer(playwright, server)
        page.evaluate("window.setVariant(0)")
        time.sleep(1)
        before = len(_named(tmp_pipeline, "overlay_toggle"))
        # Panels 3 and 1 default the estimated airway off, 0 and 2 default it on.
        for panel in (3, 0, 3, 2):
            page.evaluate(f"window.setVariant({panel})")
        time.sleep(1)
        assert len(_named(tmp_pipeline, "overlay_toggle")) == before
        page.keyboard.press("e")
        toggles = _wait_for_count(tmp_pipeline, "overlay_toggle", before + 1)
        assert len(toggles) == before + 1
        assert toggles[-1]["data"]["overlay"] == "estimated_airway"
        assert not errors, errors
        browser.close()


def test_endoluminal_view_change_is_traced_once_and_idle_posts_no_motion(server, tmp_pipeline):
    _put_settings(server, {"record_traces": True})
    with _playwright_or_skip()() as playwright:
        browser, page, errors = _open_viewer(playwright, server)
        frame = _open_endoluminal(page)
        time.sleep(1.5)
        views = len(_named(tmp_pipeline, "view_mode"))
        frame.press("v")
        found = _wait_for_count(tmp_pipeline, "view_mode", views + 1)
        assert len(found) == views + 1
        assert found[-1]["data"]["view"] in {"inside", "outside", "split"}
        moves = len(_named(tmp_pipeline, "route_position"))
        time.sleep(2)
        assert len(_named(tmp_pipeline, "route_position")) <= moves + 1, "idle must not storm"
        assert len(_named(tmp_pipeline, "view_mode")) == views + 1
        assert not errors, errors
        browser.close()


def test_endoluminal_motion_emits_one_route_position_burst(server, tmp_pipeline):
    _put_settings(server, {"record_traces": True})
    with _playwright_or_skip()() as playwright:
        browser, page, errors = _open_viewer(playwright, server)
        frame = _open_endoluminal(page)
        time.sleep(1.5)
        moves = len(_named(tmp_pipeline, "route_position"))
        # Hold ArrowUp in the endoluminal panel: the station advances along the route.
        frame.focus()
        page.keyboard.down("ArrowUp")
        time.sleep(1)
        page.keyboard.up("ArrowUp")
        found = _wait_for_count(tmp_pipeline, "route_position", moves + 1)
        assert len(found) >= moves + 1
        data = found[-1]["data"]
        assert data["count"] >= 1
        for key in ("start", "end"):
            assert len(data[key]) == 3 and all(isinstance(v, (int, float)) for v in data[key])
        assert data["start"] != data["end"], "the station must have moved"
        # Standing still after the burst must not emit another one.
        settled = len(_named(tmp_pipeline, "route_position"))
        time.sleep(2)
        assert len(_named(tmp_pipeline, "route_position")) == settled
        assert not errors, errors
        browser.close()


def test_note_carries_position_and_endoluminal_station(server, tmp_pipeline):
    _put_settings(server, {"record_traces": True})
    with _playwright_or_skip()() as playwright:
        browser, page, errors = _open_viewer(playwright, server)
        frame = _open_endoluminal(page)
        page.wait_for_function("() => window.SharedPos && window.SharedPos.get()", timeout=30_000)
        time.sleep(0.5)
        before = len(_notes(tmp_pipeline))
        frame.press("n")
        page.locator("#note-dialog").wait_for(state="visible", timeout=10_000)
        page.locator("#note-text").fill("where am I")
        page.keyboard.press("Control+Enter")
        notes = _wait_for_count(tmp_pipeline, "note", before + 1)
        data = notes[-1]["data"]
        assert len(data["position"]) == 3 and all(isinstance(v, (int, float)) for v in data["position"])
        assert data["panel"] == "endoluminal"
        assert 0 <= data["station"] <= data["length"]
        assert not errors, errors
        browser.close()


def test_route_change_clears_the_endoluminal_station_before_a_new_position_arrives(server, tmp_pipeline):
    _put_settings(server, {"record_traces": True})
    with _playwright_or_skip()() as playwright:
        browser, page, errors = _open_viewer(playwright, server)
        _open_endoluminal(page)
        page.wait_for_function("() => window.__route_state_debug.state() !== null", timeout=30_000)

        # An unchanged payload keeps the state.
        assert page.evaluate(
            "async () => { await __route_state_debug.reload(); return __route_state_debug.state() !== null; }"
        ) is True

        # Serve a payload whose route differs. reloadCasePayload runs synchronously after
        # its last await, so no iframe position can refill the state before it is read.
        def changed_route(route):
            body = route.fetch().json()
            body["route"] = [*body.get("route", []), 0]
            route.fulfill(json=body)

        page.route("**/api/cases/local-001/payload*", changed_route)
        state = page.evaluate(
            "async () => { await __route_state_debug.reload(); return __route_state_debug.state(); }"
        )
        assert state is None
        assert not errors, errors
        browser.close()
