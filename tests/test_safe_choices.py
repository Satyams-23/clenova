"""What starts ticked, what is held back, and what is asked again right before cleaning."""
import os
import time

import pytest

from clenova.core import Target, Vault, find_duplicates, find_junk, scan
from clenova.core.safety import last_copies
from conftest import write
from test_desktop_api import _api_with_events, _wait

DAY = 86400


def _age(root, days):
    t = time.time() - days * DAY
    for d, _, files in os.walk(root, topdown=False):
        for f in files:
            os.utime(os.path.join(d, f), (t, t))
        os.utime(d, (t, t))


def _project(root, days, lock=True):
    write(root / "package.json", "{}")
    write(root / "src" / "a.js", "x")
    write(root / "node_modules" / "x.js", "x" * 10)
    write(root / ".next" / "b.js", "x" * 10)
    if lock:
        write(root / "package-lock.json", "{}")
    _age(root, days)


# ---------- pre-select ----------
def test_only_resting_projects_start_ticked(tmp_path):
    _project(tmp_path / "old", 60)
    _project(tmp_path / "busy", 60)
    write(tmp_path / "busy" / "src" / "new.js", "today")
    _project(tmp_path / "nolock", 60, lock=False)
    write(tmp_path / "busy" / "__pycache__" / "m.pyc", "x")
    got = {os.path.relpath(j.path, tmp_path).replace(os.sep, "/"): j for j in find_junk(scan(str(tmp_path)))}
    assert {p: j.selected for p, j in got.items()} == {
        "old/node_modules": True, "old/.next": True, "busy/node_modules": False, "busy/.next": False,
        "nolock/node_modules": False, "nolock/.next": True, "busy/__pycache__": True}
    assert "changed today" in got["busy/node_modules"].why and "lockfile" in got["nolock/node_modules"].why


def test_fresh_npm_install_counts_as_in_use(tmp_path):
    _project(tmp_path / "p", 60)
    os.utime(tmp_path / "p" / "node_modules")
    assert not next(j for j in find_junk(scan(str(tmp_path))) if j.path.endswith("node_modules")).selected


def test_lockfile_of_a_monorepo_is_found(tmp_path):
    _project(tmp_path / "mono" / "packages" / "a", 60, lock=False)
    write(tmp_path / "mono" / "yarn.lock", "")
    _age(tmp_path / "mono", 60)
    assert all(j.selected for j in find_junk(scan(str(tmp_path))))


# ---------- one copy always stays ----------
def _copies(tmp_path, n=3):
    for i in range(n):
        write(tmp_path / f"d{i}" / "same.bin", b"same" * 1000)
        os.utime(tmp_path / f"d{i}" / "same.bin", (1_700_000_000 + i, 1_700_000_000 + i))
    [g], _ = find_duplicates(scan(str(tmp_path)).files)
    extras = [Target(f.path, f.size, f.mtime, False, "copy", copies=tuple(x for x in g.files if x is not f))
              for f in g.extras()]
    k = g.keeper()
    return Target(k.path, k.size, k.mtime, False, "installer"), extras


def test_normal_duplicates_are_not_held(tmp_path):
    _, extras = _copies(tmp_path)
    assert last_copies(extras) == {}


def test_keeper_ticked_on_another_tab(tmp_path):
    keep, extras = _copies(tmp_path)
    op = Vault().move([keep, *extras])
    assert len(op.items) == 2 and op.blocked == [(extras[0].path, "last copy - kept")]
    assert os.path.exists(extras[0].path)


def test_keeper_inside_a_chosen_folder(tmp_path):
    keep, extras = _copies(tmp_path)
    folder = Target(os.path.dirname(keep.path), 0, 0, True, "junk")
    assert list(last_copies([folder, *extras])) == [extras[0].path]


@pytest.mark.parametrize("change", ["deleted", "edited"])
def test_keeper_gone_or_edited_since_the_scan(tmp_path, change):
    keep, extras = _copies(tmp_path)
    if change == "deleted":
        os.remove(keep.path)
    else:
        write(keep.path, "other content")
    assert list(last_copies(extras)) == [extras[0].path]


# ---------- app opened after the scan ----------
def test_app_is_asked_again_before_cleaning(tmp_path, monkeypatch):
    d = os.path.dirname(write(tmp_path / "Cache" / "x", b"x" * 10))
    t = Target(d, 10, 0, True, "Chrome cache", apps=("chrome.exe",))
    monkeypatch.setattr("clenova.core.vault.running_processes", lambda: {"chrome.exe"})
    op = Vault().move([t])
    assert op.blocked == [(d, "chrome.exe is running - close it first")] and os.path.exists(d)
    monkeypatch.setattr("clenova.core.vault.running_processes", lambda: set())
    assert len(Vault().move([t]).items) == 1


def test_desktop_unblocks_when_the_app_is_closed(tree, monkeypatch):
    api, events = _api_with_events()
    api.start_scan(tree, {"system": False})
    _wait(events, "dupes_done")
    d = os.path.join(tree, "photos")
    api._targets[d] = Target(d, 1, 0, True, "Chrome cache", apps=("chrome.exe",))
    procs = {"chrome.exe"}
    monkeypatch.setattr("clenova.desktop.api.running_processes", lambda: procs)
    assert api.check_lists()["blocked"] == {d: "chrome.exe is running - close it first"}
    assert not api.clean([d])["ok"]
    assert api.check_lists()["blocked"] == {}
    procs = set()
    assert api.check_lists()["blocked"] == {d: None} and d not in api._blocked


def test_desktop_plan_says_what_stays(tree):
    api, events = _api_with_events()
    api.start_scan(tree, {"system": False})
    _wait(events, "dupes_done")
    files = next(e for e in events if e["type"] == "dupe_group")["group"]["files"]
    keep, copy = (next(f["path"] for f in files if f["keep"] is k) for k in (True, False))
    st = os.stat(keep)
    api._targets[keep] = Target(keep, st.st_size, st.st_mtime, False, "installer")
    plan = api.plan([keep, copy])
    assert plan["count"] == 1 and plan["held"] == [copy]


def test_temp_in_its_short_form_is_still_temp(tmp_path, monkeypatch):
    """TEMP can be C:\\Users\\RUNNER~1\\... while the scan sees the long name (found on GitHub's Windows PC)."""
    import ctypes
    from clenova.core.safety import belongs_to_app
    local = tmp_path / "a long user name" / "Local"
    temp = local / "Temp folder here"
    (temp / "proj").mkdir(parents=True)
    buf = ctypes.create_unicode_buffer(600)
    ctypes.windll.kernel32.GetShortPathNameW(str(temp), buf, 600)
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.setenv("TEMP", buf.value or str(temp))
    monkeypatch.setenv("TMP", buf.value or str(temp))
    assert not belongs_to_app(str(temp / "proj"))
    assert belongs_to_app(str(local / "SomeApp" / "node_modules"))
