"""Cases from the QA plan (IDs in TEST_PLAN.md) that no other test covered.
Every test looks at the real files on disk afterwards, not only at the returned numbers."""
import os
import random
import subprocess

import pytest

from clenova.core import Target, Vault, admin, find_duplicates, find_junk, no_dupe_zones, safety, scan
from clenova.core.paths import long_path
from clenova.core.vault import _force_remove
from conftest import write
from test_desktop_api import _api_with_events, _wait

win_only = pytest.mark.skipif(os.name != "nt", reason="Windows")


def _target(path, is_dir=False):
    st = os.stat(long_path(path))
    return Target(path, st.st_size, st.st_mtime, is_dir, "t")


# ---------- A. scanner ----------
def test_sc05_folder_without_permission(tmp_path, monkeypatch):
    write(tmp_path / "ok" / "a.txt", b"12345")
    write(tmp_path / "secret" / "b.txt", b"123")
    real = os.scandir

    def deny(p):
        if str(p).endswith("secret"):
            raise PermissionError(13, "Access is denied")
        return real(p)
    monkeypatch.setattr(os, "scandir", deny)
    r = scan(str(tmp_path))
    assert r.total_size == 5 and [e[0] for e in r.errors] == [str(tmp_path / "secret")]


def test_sc06_empty_folder(tmp_path):
    r = scan(str(tmp_path / "."))
    assert (r.total_size, r.files, r.errors, find_junk(r)) == (0, [], [], [])
    assert find_duplicates(r.files)[0] == []


@pytest.fixture
def deep(tmp_path):
    """A folder more than 260 characters down, holding two identical files and a node_modules."""
    d = os.path.join(str(tmp_path / "root"), *["d" * 50] * 6)
    os.makedirs(long_path(os.path.join(d, "node_modules")))
    for name, body in (("x.bin", b"z" * 5000), ("y.bin", b"z" * 5000), ("package.json", b"{}"),
                       (os.path.join("node_modules", "i.js"), b"i" * 70)):
        with open(long_path(os.path.join(d, name)), "wb") as f:
            f.write(body)
    yield str(tmp_path / "root"), d
    _force_remove(str(tmp_path / "root"))


def test_sc07_long_paths_scan_clean_undo(deep):
    root, d = deep
    r = scan(root)
    assert r.total_size == 10072 and not r.errors                 # was 0 bytes before 0.2.6
    assert not any(f.path.startswith("\\\\?\\") for f in r.files)  # people never see the \\?\ form
    [g], _ = find_duplicates(r.files)
    [j] = find_junk(r)
    assert j.path == os.path.join(d, "node_modules")
    v = Vault()
    op = v.move([Target(j.path, j.size, j.mtime, True, "deps", j.files), _target(g.extras()[0].path)])
    assert op.count("vault") == 2 and not op.failed and not op.blocked   # the Recycle Bin can't take them
    assert scan(root).total_size == 5002
    assert len(v.undo().items) == 2 and scan(root).total_size == 10072


def test_sc07_long_items_stay_on_the_desktop_lists(deep):
    root, d = deep
    api, events = _api_with_events()
    api.start_scan(root, {"system": False})
    _wait(events, "dupes_done")
    assert any(e["type"] == "dupe_group" for e in events)
    assert api.check_lists()["paths"] == []


# ---------- B. junk ----------
def test_jk02_node_modules_without_a_project_is_not_junk(tmp_path):
    write(tmp_path / "node_modules" / "my-notes.txt", "real work")
    assert find_junk(scan(str(tmp_path))) == []


@pytest.mark.parametrize("name", ["build", "dist", "target", "venv", ".venv", "node_modules", ".next", ".gradle"])
def test_jk07_documents_are_never_junk_by_name_alone(tmp_path, name):
    write(tmp_path / name / "passport.pdf", b"important")
    write(tmp_path / name / "photos" / "family.jpg", b"important")
    assert find_junk(scan(str(tmp_path))) == []


# ---------- C. duplicates ----------
def _groups(root, **kw):
    return find_duplicates(scan(str(root)).files, min_size=1, **kw)[0]


def test_dp02_dp03_dp04_content_decides_not_the_name(tmp_path):
    write(tmp_path / "a" / "report.docx", b"A" * 3000)
    write(tmp_path / "b" / "report.docx", b"B" * 3000)            # same name and size, other content
    write(tmp_path / "c" / "report.docx", b"A" * 3001)            # same start, other size
    write(tmp_path / "d" / "copy of it.bak", b"A" * 3000)         # other name, same content
    [g] = _groups(tmp_path)
    assert {os.path.basename(os.path.dirname(f.path)) for f in g.files} == {"a", "d"}


def test_difference_in_the_middle_is_seen(tmp_path):
    """Start and end are equal, so the quick hash matches: only the full hash can tell."""
    body = bytearray(b"m" * 600_000)
    write(tmp_path / "a.bin", bytes(body))
    body[300_000] ^= 1
    write(tmp_path / "b.bin", bytes(body))
    assert _groups(tmp_path) == []


def test_dp07_hard_links_are_not_duplicates(tmp_path):
    a = write(tmp_path / "a.bin", b"h" * 4000)
    os.link(a, tmp_path / "b.bin")
    assert _groups(tmp_path) == []
    write(tmp_path / "c.bin", b"h" * 4000)
    [g] = _groups(tmp_path)
    assert len(g.files) == 2 and g.wasted == 4000


def test_dp08_protected_folders_are_left_out(tmp_path, monkeypatch):
    monkeypatch.setenv("ProgramFiles", str(tmp_path / "Program Files"))
    write(tmp_path / "Program Files" / "App" / "lib.dll", b"p" * 4000)
    write(tmp_path / "mine" / "lib.dll", b"p" * 4000)
    assert _groups(tmp_path, skip=no_dupe_zones()) == []


# ---------- D. protected places, whatever the lists say ----------
@win_only
@pytest.mark.parametrize("path", [
    "C:\\", os.path.expandvars(r"%SystemRoot%"), os.path.expandvars(r"%SystemRoot%\System32\drivers"),
    os.path.expandvars(r"%ProgramFiles%\Anything"), os.path.expandvars(r"%ProgramData%\x"),
    os.path.expandvars(r"%LOCALAPPDATA%\Programs\App"), os.path.expanduser("~"),
    os.path.expanduser(r"~\Documents"), os.path.expanduser("~\\DESKTOP\\"), os.path.expanduser(r"~\Desktop\x\..")])
def test_protected_places_are_always_refused(path):
    assert safety.check(Target(path, 0, 0, True, "t")) in ("drive root", "system location", "personal folder")


def test_random_cleans_never_lose_a_byte(tmp_path):
    """40 random rounds of clean / restore / stop: what is on disk plus what is in History is always everything."""
    rnd = random.Random(7)
    root = tmp_path / "d"
    want = {write(root / f"{i % 5}" / f"f{i}.bin", bytes([i]) * (i + 1)): bytes([i]) * (i + 1) for i in range(60)}
    v = Vault(use_recycle_bin=False)
    for _ in range(40):
        here = [p for p in want if os.path.exists(p)]
        if here and rnd.random() < 0.6:
            left = [rnd.randint(0, 2)]

            def stop():
                left[0] -= 1
                return left[0] < 0
            v.move([_target(p) for p in rnd.sample(here, rnd.randint(1, len(here)))], should_stop=stop)
        elif v.can_undo():
            live = [(d["id"], n) for d in v.refresh() for n, i in enumerate(d["items"]) if i["state"] == "in_vault"]
            v.restore(rnd.sample(live, rnd.randint(1, len(live))))
        stored = {i["original"]: i["stored"] for d in v.refresh() for i in d["items"] if i["state"] == "in_vault"}
        for p, body in want.items():
            assert os.path.exists(p) != (p in stored)
            with open(stored.get(p, p), "rb") as f:
                assert f.read() == body


# ---------- F. system cleanup (fake Windows folder, no real service or DISM is touched) ----------
@pytest.fixture
def fake_windows(tmp_path, monkeypatch):
    monkeypatch.setattr(admin, "windows_dir", lambda: str(tmp_path / "Windows"))
    monkeypatch.setattr(admin, "restart_pending", lambda: False)

    def no_tools(args, timeout):
        raise AssertionError(f"a test must not run {args}")
    monkeypatch.setattr(admin, "_run", no_tools)
    return tmp_path / "Windows"


@win_only
def test_sy06_service_that_does_not_stop(fake_windows, monkeypatch):
    cab = write(fake_windows / "SoftwareDistribution" / "Download" / "u.cab", b"u")
    calls = []
    monkeypatch.setattr(admin, "_service_state", lambda name: 4)
    monkeypatch.setattr(admin, "_stop_service", lambda name: False)
    monkeypatch.setattr(admin, "_run", lambda a, t: calls.append(a[1]) or (0, ""))
    r = admin.run_task(admin.BY_ID["update_cache"])
    assert not r["ok"] and "busy" in r["error"] and os.path.exists(cab)
    assert calls == ["start"]                                     # and it is started again


@win_only
def test_sy07_dism_error_is_reported(fake_windows, monkeypatch):
    monkeypatch.setattr(admin, "_free_space", lambda: 100)
    monkeypatch.setattr(admin, "_run", lambda a, t: (0x800F081F, ""))
    r = admin.run_task(admin.BY_ID["component_store"])
    assert not r["ok"] and "0x800f081f" in r["error"] and r["freed"] == 0


@win_only
def test_sy08_only_the_chosen_task_runs(fake_windows):
    dump = write(fake_windows / "MEMORY.DMP", b"d" * 9)
    cab = write(fake_windows / "SoftwareDistribution" / "Download" / "u.cab", b"u")
    sent = []
    admin.run_tasks(["crash_dumps"], sent.append)
    assert [r["id"] for r in sent[-1]["results"]] == ["crash_dumps"]
    assert not os.path.exists(dump) and os.path.exists(cab)


@win_only
def test_sy08_one_broken_task_does_not_stop_the_next(fake_windows, monkeypatch):
    dump = write(fake_windows / "MEMORY.DMP", b"d" * 9)
    real = admin.run_task
    monkeypatch.setattr(admin, "run_task", lambda t: (_ for _ in ()).throw(
        subprocess.TimeoutExpired("dism", 1)) if t.id == "component_store" else real(t))
    sent = []
    admin.run_tasks(["component_store", "crash_dumps"], sent.append)
    ok = {r["id"]: r["ok"] for r in sent[-1]["results"]}
    assert ok == {"component_store": False, "crash_dumps": True} and not os.path.exists(dump)
