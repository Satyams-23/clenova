"""System cleanup (core/admin.py). Tests use throwaway folders and never ask for real admin rights."""
import os
import subprocess
import threading
import time

import pytest

from conftest import write

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows-only feature")
OLD = time.time() - 3 * 86400


@pytest.fixture(autouse=True)
def no_real_system(tmp_path, monkeypatch):
    """Whatever a test does, Windows' own folders, tools and UAC are out of reach."""
    from clenova.core import admin
    bases = {"win": str(tmp_path / "Windows"), "data": str(tmp_path / "ProgramData")}
    monkeypatch.setattr(admin, "_bases", lambda: bases)
    monkeypatch.setattr(admin, "restart_pending", lambda: False)
    monkeypatch.setattr(admin, "is_admin", lambda: False)

    def forbidden(*a, **k):
        raise AssertionError("a test tried to run a real system tool")
    monkeypatch.setattr(admin, "_run", forbidden)
    return tmp_path


def _age(path, t=OLD):
    os.utime(path, (t, t))


def test_only_known_ids():
    from clenova.core.admin import valid_ids
    assert valid_ids(["system_temp", "C:\\Users", "x; del", None, 5, "update_cache", "system_temp"]) \
        == ["update_cache", "system_temp"]


def test_clean_folder_keeps_the_folder_and_readonly_is_no_problem(tmp_path):
    from clenova.core.admin import clean_folder
    d = tmp_path / "Download"
    write(d / "a" / "b" / "big.cab", b"x" * 5000)
    ro = write(d / "readonly.bin", b"y" * 100)
    os.chmod(ro, 0o444)
    r = clean_folder(str(d))
    assert r == {"freed": 5100, "deleted": 2, "skipped": 0}
    assert d.is_dir() and os.listdir(d) == []


def test_junction_is_removed_but_never_followed(tmp_path):
    from clenova.core.admin import clean_folder
    precious = write(tmp_path / "System32" / "kernel.dll", b"precious")
    d = tmp_path / "Temp"
    d.mkdir()
    subprocess.run(["cmd", "/c", "mklink", "/J", str(d / "evil"), str(tmp_path / "System32")],
                   check=True, capture_output=True)
    clean_folder(str(d))
    assert os.path.exists(precious)
    assert os.listdir(d) == []               # the link itself is gone


def test_base_folder_replaced_by_junction_is_refused(tmp_path):
    from clenova.core.admin import clean_folder
    precious = write(tmp_path / "System32" / "kernel.dll", b"precious")
    subprocess.run(["cmd", "/c", "mklink", "/J", str(tmp_path / "Temp"), str(tmp_path / "System32")],
                   check=True, capture_output=True)
    assert clean_folder(str(tmp_path / "Temp"))["deleted"] == 0
    assert os.path.exists(precious)


def test_swap_between_look_and_delete_is_caught(tmp_path):
    """The race: a parent folder becomes a junction after we listed it."""
    from clenova.core.admin import _delete, real_path
    precious = write(tmp_path / "System32" / "kernel.dll", b"precious")
    (tmp_path / "Temp").mkdir()
    base = real_path(str(tmp_path / "Temp"))
    subprocess.run(["cmd", "/c", "mklink", "/J", str(tmp_path / "Temp" / "sub"), str(tmp_path / "System32")],
                   check=True, capture_output=True)
    with pytest.raises(PermissionError):
        _delete(str(tmp_path / "Temp" / "sub" / "kernel.dll"), base)
    assert os.path.exists(precious)


def test_new_temp_files_and_files_in_use_stay(tmp_path, monkeypatch):
    from clenova.core import admin
    d = tmp_path / "Windows" / "Temp"
    new = write(d / "new.tmp", b"n" * 10)
    old = write(d / "old.tmp", b"o" * 10)
    _age(old)
    # a freshly made file always has a new creation time, so pretend a day and more has passed
    r = admin.clean_folder(str(d), min_age_hours=24)
    assert r["deleted"] == 0 and os.path.exists(new) and os.path.exists(old)
    monkeypatch.setattr(admin.time, "time", lambda: OLD + 30 * 86400)
    with open(new, "rb"):                    # open without delete-sharing, like most apps
        r = admin.clean_folder(str(d), min_age_hours=24)
    assert r == {"freed": 10, "deleted": 1, "skipped": 1} and os.path.exists(new)


def test_update_cache_stops_and_restarts_only_running_services(tmp_path, monkeypatch):
    from clenova.core import admin
    write(tmp_path / "Windows" / "SoftwareDistribution" / "Download" / "u.cab", b"u" * 700)
    state = {"wuauserv": 4, "bits": 1}
    calls = []

    def fake(args, timeout):
        if args[1] == "query":
            return 0, f"SERVICE_NAME: {args[2]}\n  TYPE  : 30  WIN32\n  ETAT  : {state[args[2]]}  X\n  EXIT : 0 (0x0)\n"
        calls.append(tuple(args[1:]))
        state[args[2]] = 1 if args[1] == "stop" else 4
        return 0, ""
    monkeypatch.setattr(admin, "_run", fake)
    r = admin.run_task(admin.BY_ID["update_cache"])
    assert r["ok"] and r["freed"] == 700
    assert calls == [("stop", "wuauserv"), ("start", "wuauserv")]


def test_waiting_restart_blocks_update_cleanup(tmp_path, monkeypatch):
    from clenova.core import admin
    f = write(tmp_path / "Windows" / "SoftwareDistribution" / "Download" / "u.cab", b"u")
    monkeypatch.setattr(admin, "restart_pending", lambda: True)
    r = admin.run_task(admin.BY_ID["update_cache"])
    assert not r["ok"] and "restart" in r["error"] and os.path.exists(f)


def test_crash_dump_file(tmp_path):
    from clenova.core import admin
    dump = write(tmp_path / "Windows" / "MEMORY.DMP", b"d" * 900)
    other = write(tmp_path / "Windows" / "notepad.exe", b"keep")
    r = admin.run_task(admin.BY_ID["crash_dumps"])
    assert r["freed"] == 900 and not os.path.exists(dump) and os.path.exists(other)


def test_list_tasks_sizes_and_defaults(tmp_path):
    from clenova.core import admin
    write(tmp_path / "Windows" / "SoftwareDistribution" / "Download" / "u.cab", b"u" * 700)
    write(tmp_path / "Windows" / "MEMORY.DMP", b"d" * 900)
    t = {x["id"]: x for x in admin.list_tasks()}
    assert t["update_cache"]["size"] == 700 and t["update_cache"]["selected"]
    assert t["crash_dumps"]["size"] == 900 and not t["crash_dumps"]["selected"]
    assert t["component_store"]["size"] is None and not t["component_store"]["selected"]
    assert t["system_temp"]["size"] == 0 and not t["system_temp"]["selected"]


def test_worker_talks_over_the_real_pipe(tmp_path, monkeypatch):
    """Everything except the UAC prompt: the worker runs in a thread instead of an admin process."""
    from clenova.core import admin
    dump = write(tmp_path / "Windows" / "MEMORY.DMP", b"d" * 900)
    seen = []

    def start(args):
        monkeypatch.setattr(admin, "is_admin", lambda: True)      # inside the worker
        th = threading.Thread(target=admin.worker_main, args=(args,))
        th.start()
        return th
    r = admin.clean(["crash_dumps", "nonsense"], on_progress=seen.append, start=start, wait=lambda th: th.join(20))
    assert r["ok"] and r["freed"] == 900 and [x["id"] for x in r["results"]] == ["crash_dumps"]
    assert seen[0]["name"] == "Blue screen dumps" and not os.path.exists(dump)


def test_declined_or_crashed_worker_never_hangs(tmp_path):
    from clenova.core import admin

    def no(args):
        raise admin.Declined
    t0 = time.time()
    r = admin.clean(["crash_dumps"], start=no)
    assert not r["ok"] and "nothing was deleted" in r["error"] and time.time() - t0 < 5
    r = admin.clean(["crash_dumps"], start=lambda a: None, wait=lambda p: None)
    assert not r["ok"] and "stopped" in r["error"]


def test_worker_refuses_without_admin_or_with_strange_arguments():
    from clenova.core import admin
    assert admin.worker_main(["scan", "."]) is False              # normal start
    assert admin.worker_main([admin.WORKER_FLAG, "\\\\evil\\pipe\\x", "00", "system_temp"]) is True
    assert admin.worker_main([admin.WORKER_FLAG, admin.PIPE_PREFIX + "x", "00", "system_temp"]) is True


def test_desktop_api_sends_result(monkeypatch):
    from clenova.core import admin
    from clenova.desktop.api import Api
    api, events = Api(), []
    api._emit = events.append
    assert not api.admin_clean(["C:\\Windows"])["ok"]
    monkeypatch.setattr(admin, "clean", lambda ids, on_progress: (
        on_progress({"name": "x", "done": 0, "total": 1}), {"ok": True, "freed": 5, "results": [], "error": ""})[1])
    assert api.admin_clean(["system_temp"])["ok"]
    end = time.time() + 5
    while time.time() < end and not any(e["type"] == "admin_done" for e in events):
        time.sleep(0.02)
    assert [e["type"] for e in events] == ["admin_progress", "admin_done"]
