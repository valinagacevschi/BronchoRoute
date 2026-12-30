# Changes: cover Windows subprocess, atomic JSON, and sidecar startup stability.
from __future__ import annotations

import errno
import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

import atomic_json
import paths
import repo_root
import run_nodules
import run_totalsegmentator

repo_root.ensure()

from app import cases, imports, jobs, library  # noqa: E402


def test_job_env_forces_utf8(monkeypatch):
    monkeypatch.setenv("PYTHONUTF8", "0")
    monkeypatch.setenv("PYTHONIOENCODING", "cp1252")
    env = jobs._clean_env()
    assert env["PYTHONUTF8"] == "1"
    assert env["PYTHONIOENCODING"] == "utf-8"


def test_windows_launcher_uses_utf8_and_hides_console(monkeypatch, tmp_path):
    options = {}
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)
    monkeypatch.setattr(subprocess, "Popen", lambda _cmd, **kwargs: options.update(kwargs))
    jobs._default_launcher(["python"], tmp_path)
    assert options["encoding"] == "utf-8"
    assert options["errors"] == "replace"
    assert options["creationflags"] == subprocess.CREATE_NO_WINDOW


def test_job_pipe_reads_past_invalid_utf8(tmp_path):
    with jobs._default_launcher([
        sys.executable, "-c",
        r"import os; os.write(1, b'\xe2\x96\x88\n\xff\nfinished\n')",
    ], tmp_path) as proc:
        assert proc.communicate(timeout=5)[0].splitlines() == ["█", "\ufffd", "finished"]
        assert proc.returncode == 0


def test_windows_probe_timeout_is_best_effort(monkeypatch):
    options = {}
    monkeypatch.setattr(subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)

    def timeout(cmd, **kwargs):
        options.update(kwargs)
        raise subprocess.TimeoutExpired(cmd, kwargs.get("timeout"))

    monkeypatch.setattr(subprocess, "run", timeout)
    assert jobs._windows_process_command(123) == ""
    assert options["encoding"] == "utf-8"
    assert options["errors"] == "replace"
    assert options["creationflags"] == subprocess.CREATE_NO_WINDOW
    assert 0 < options["timeout"] <= 10


@pytest.mark.parametrize("command", [
    r'"C:\Program Files\BronchoRoute\python.exe" "C:\Program Files\BronchoRoute\run_totalsegmentator.py"',
    r'C:\BronchoRoute\python.exe C:\BronchoRoute\run_totalsegmentator.py',
])
def test_windows_pipeline_command_preserves_backslashes(monkeypatch, command):
    monkeypatch.setattr(sys, "platform", "win32")
    assert jobs._command_runs_pipeline_script(command)
    assert not jobs._command_runs_pipeline_script(command.replace("run_totalsegmentator.py", "unrelated.py"))


@pytest.mark.parametrize(("signature", "reason"), [
    ("MemoryError", "ran out of memory"),
    ("RuntimeError: CUDA out of memory", "ran out of memory"),
    ("PermissionError: [WinError 5] Access is denied", "access was denied"),
    ("OSError: [WinError 5] Access is denied", "access was denied"),
    ("ImportError: DLL load failed while importing _C", "could not load a required dependency"),
    ("ImportError: cannot import name example", "could not load a required dependency"),
    ("FileNotFoundError: checkpoint_final.pth", "model weights are missing"),
    ("Missing weights for lung_vessels", "model weights are missing"),
])
def test_failure_message_classifies_child_errors(signature, reason):
    job = jobs.JobState("local-001", "segment", log_lines=["step: segmentation", signature])
    assert jobs._failure_message(job) == f"segmentation step failed: {reason}"
    assert job.snapshot()["log_tail"][-1] == signature


def test_atomic_json_retries_permission_error(monkeypatch, tmp_path):
    real_replace = atomic_json.os.replace
    calls = []

    def replace(source, target):
        calls.append(source)
        if len(calls) < 3:
            raise PermissionError(errno.EACCES, "sharing violation")
        real_replace(source, target)

    monkeypatch.setattr(atomic_json.os, "replace", replace)
    path = tmp_path / "case.json"
    atomic_json.atomic_write_json(path, {"series": "Pédiatrie"})
    assert json.loads(path.read_text(encoding="utf-8")) == {"series": "Pédiatrie"}
    assert len(calls) == 3
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.skipif(sys.platform != "win32", reason="requires Windows msvcrt byte locks")
def test_windows_json_lock_retries_byte_zero(monkeypatch, tmp_path):
    msvcrt = atomic_json.msvcrt
    real_locking = msvcrt.locking
    calls = []

    def locking(fd, mode, count):
        calls.append((mode, atomic_json.os.lseek(fd, 0, 1), count))
        if len(calls) == 1:
            raise PermissionError(errno.EACCES, "lock is busy")
        real_locking(fd, mode, count)

    monkeypatch.setattr(msvcrt, "locking", locking)
    with atomic_json.json_file_lock(tmp_path / "case.json"):
        assert (tmp_path / "case.json.lock").stat().st_size >= 1
    assert calls == [(msvcrt.LK_NBLCK, 0, 1)] * 2 + [(msvcrt.LK_UNLCK, 0, 1)]


def test_sidecar_starts_with_unreadable_cases_and_locked_tmp(monkeypatch, tmp_path):
    monkeypatch.delenv("LUNGNAV_VIEWER_ONLY", raising=False)
    for name, relative in (
        ("PIPELINE", "."), ("LOCAL_CASES", "cases"), ("TMP_DIR", "tmp"), ("LOG_DIR", "logs"),
        ("OUT", "out"), ("TS_OUT", "ts_out"),
    ):
        monkeypatch.setattr(paths, name, tmp_path / relative)
    for case_id, contents in (("local-001", b"\xff"), ("local-002", b"{"), ("local-003", b"[]")):
        case_json = paths.LOCAL_CASES / case_id / "case.json"
        case_json.parent.mkdir(parents=True)
        case_json.write_bytes(contents)
    good_case = paths.LOCAL_CASES / "local-004" / "case.json"
    good_case.parent.mkdir()
    good_case.write_text('{"source":{"series_description":"Pédiatrie"}}', encoding="utf-8")
    paths.TMP_DIR.mkdir()
    locked = paths.TMP_DIR / "locked"
    locked.touch()
    (paths.TMP_DIR / "other").touch()
    real_unlink = Path.unlink

    def unlink(path, *args, **kwargs):
        if path == locked:
            raise PermissionError("locked file")
        return real_unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", unlink)
    handler = jobs.initialize_sidecar()
    try:
        assert handler.encoding == "utf-8"
        assert list(paths.TMP_DIR.iterdir()) == [locked]
        assert len(list(paths.LOCAL_CASES.glob("*/case.json"))) == 4
        assert [row["id"] for row in cases.list_cases()] == ["local-004"]
        assert [row["series_description"] for row in library.list_library()["cases"]] == ["Pédiatrie"]
    finally:
        jobs.close_sidecar_log(handler)


@pytest.mark.parametrize("platform", ["darwin", "win32"])
def test_totalsegmentator_windows_worker_flags(monkeypatch, tmp_path, platform):
    monkeypatch.setattr(sys, "platform", platform)
    calls = []

    def capture(cmd, **options):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(subprocess, "run", capture)
    run_totalsegmentator.run(["python", "-m", "totalsegmentator.bin.TotalSegmentator"])
    calls.append(run_nodules.nodule_command(tmp_path / "ct", tmp_path / "out", tmp_path / "lobes"))
    for cmd in calls:
        if platform == "win32":
            assert cmd[cmd.index("--nr_thr_saving") + 1] == "1"
            assert cmd[cmd.index("--nr_thr_resamp") + 1] == "1"
        else:
            assert "--nr_thr_saving" not in cmd
            assert "--nr_thr_resamp" not in cmd


def test_nodules_streams_child_output_and_times_out(monkeypatch, capfd):
    monkeypatch.setattr(run_nodules, "TASK_TIMEOUT_S", 1, raising=False)
    with pytest.raises(TimeoutError, match="timed out"):
        run_nodules.run_task([
            sys.executable, "-c",
            "import sys, time; print('nodule progress'); print('nodule stderr', file=sys.stderr); time.sleep(30)",
        ])
    output = capfd.readouterr()
    assert "nodule progress" in output.out
    assert "nodule stderr" in output.err


def test_windows_nodule_timeout_terminates_the_process_tree(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)
    proc = MagicMock(pid=321)
    proc.__enter__.return_value = proc
    proc.wait.side_effect = subprocess.TimeoutExpired(["python"], 1)
    proc.poll.return_value = None
    monkeypatch.setattr(subprocess, "Popen", lambda *_args, **_kwargs: proc)
    taskkill = MagicMock(side_effect=subprocess.TimeoutExpired(["taskkill"], 5))
    monkeypatch.setattr(subprocess, "run", taskkill)
    with pytest.raises(TimeoutError, match="timed out"):
        run_nodules.run_task(["python"])
    assert taskkill.call_args.args[0] == ["taskkill", "/PID", "321", "/T", "/F"]
    assert taskkill.call_args.kwargs["timeout"] == 5
    proc.kill.assert_called_once()


def test_windows_rar_uses_tar_fallback(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(paths, "TMP_DIR", tmp_path / "tmp")
    monkeypatch.setattr(imports.shutil, "which", lambda name: "tar.exe" if name == "tar" else None)

    class EmptyArchive:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def infolist(self):
            return []

    monkeypatch.setattr(imports.rarfile, "RarFile", lambda _path: EmptyArchive())
    calls = []

    def capture(cmd, **kwargs):
        calls.append((cmd[0], kwargs["encoding"], kwargs["errors"]))
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(subprocess, "run", capture)
    assert imports._extract_rar(tmp_path / "synthetic.rar").is_dir()
    assert calls == [("tar.exe", "utf-8", "replace")]
