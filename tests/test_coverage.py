"""v4: wider coverage - auto-found app caches, fast parallel sizes, Recycle Bin size,
OneDrive online-only files, space Windows manages."""
import ctypes
import os
import struct

import pytest

from clenova.core import scan
from conftest import write

win_only = pytest.mark.skipif(os.name != "nt", reason="Windows-only feature")


# ---------- parallel sizes ----------
def test_measure_many_matches_scanner(tree):
    from clenova.core.systemjunk import measure_many
    nm = os.path.join(tree, "app", "node_modules")
    db = os.path.join(tree, "Thumbs.db")
    r = scan(tree)
    got = measure_many([tree, nm, db, os.path.join(tree, "missing")])
    assert got[tree] == (r.total_size, len(r.files))
    assert got[nm] == (8000, 2)
    assert got[db] == (100, 1)
    assert os.path.join(tree, "missing") not in got


# ---------- auto-found Electron/Chromium app caches ----------
def _electron_app(base, name, cache_bytes=400):
    write(base / name / "Cache" / "Cache_Data" / "data_0", b"c" * cache_bytes)
    write(base / name / "Code Cache" / "js" / "x", b"j" * 100)
    write(base / name / "Local Storage" / "leveldb" / "000003.log", b"keep me")   # user data - never listed
    write(base / name / "Preferences", "{}")


def test_discover_app_caches(tmp_path, monkeypatch):
    from clenova.core.systemjunk import discover_app_caches, find_system_junk
    roaming = tmp_path / "Roaming"
    _electron_app(roaming, "NoteApp")
    _electron_app(roaming / "Vendor", "Studio")            # vendor\app layout
    write(roaming / "NotAnApp" / "Cache" / "x", b"z" * 50)  # Cache but no Chromium marker -> ignored
    locs = discover_app_caches((str(roaming),))
    names = sorted(l.name for l in locs)
    assert names == ["NoteApp cache", "Studio cache"]
    assert all(not l.selected for l in locs)               # unknown apps start unticked

    monkeypatch.setattr("clenova.core.systemjunk.running_processes", lambda: set())
    items = find_system_junk(locs, discover=False)
    paths = {os.path.basename(i.path) for i in items}
    assert paths == {"Cache", "Code Cache"}                # Local Storage is never touched
    note = next(i for i in items if "NoteApp" in i.path and i.path.endswith("Cache") and "Code" not in i.path)
    assert note.size == 400 and not note.selected


def test_pretty_app_name():
    from clenova.core.systemjunk import pretty_app_name
    assert pretty_app_name("claude_pzs8sxrjxfjjc") == "Claude"
    assert pretty_app_name("ai.opencode.desktop") == "Opencode"
    assert pretty_app_name("postman") == "Postman"


@win_only
def test_open_profile_blocks_its_cache(tmp_path, monkeypatch):
    """A running Chromium/Electron app holds `lockfile` open with no sharing -> its cache is blocked."""
    from clenova.core.systemjunk import Location, find_system_junk, profile_in_use
    _electron_app(tmp_path, "Chat")
    lock = tmp_path / "Chat" / "lockfile"
    lock.write_bytes(b"")
    loc = Location("Chat cache", (str(tmp_path / "Chat" / "Cache"),), "chat", apps=("chat.exe",))
    monkeypatch.setattr("clenova.core.systemjunk.running_processes", lambda: set())

    assert not profile_in_use(str(tmp_path / "Chat" / "Cache"))         # lockfile exists but is free
    k32 = ctypes.windll.kernel32
    k32.CreateFileW.restype = ctypes.c_void_p
    h = k32.CreateFileW(str(lock), 0xC0000000, 0, None, 3, 0, None)     # GENERIC_RW, share NONE, OPEN_EXISTING
    try:
        assert profile_in_use(str(tmp_path / "Chat" / "Cache"))
        [item] = find_system_junk((loc,), discover=False)
        assert item.blocked_by and not item.selected
    finally:
        k32.CloseHandle(ctypes.c_void_p(h))


# ---------- OneDrive online-only files ----------
@win_only
def test_cloud_only_files_not_counted_or_read(tmp_path):
    from clenova.core import find_duplicates
    body = os.urandom(5000)
    a = write(tmp_path / "local.bin", body)
    b = write(tmp_path / "cloud.bin", body)                            # identical content
    FILE_ATTRIBUTE_OFFLINE = 0x1000
    assert ctypes.windll.kernel32.SetFileAttributesW(b, FILE_ATTRIBUTE_OFFLINE)
    r = scan(str(tmp_path))
    assert [f.path for f in r.files] == [a]
    assert r.cloud_files == 1 and r.cloud_bytes == 5000 and r.total_size == 5000
    groups, _ = find_duplicates(r.files)
    assert groups == []                                                 # never hashed -> never downloaded


# ---------- Recycle Bin size ----------
def test_recycle_bin_summary_reads_sizes_from_info_files(tmp_path):
    from clenova.core import recyclebin
    sid = tmp_path / "$Recycle.Bin" / "S-1-5-21-test"
    path = "C:\\old\\movie.mp4".encode("utf-16-le")
    for n, size in enumerate((1000, 2500)):
        raw = struct.pack("<qqq", 2, size, 0) + struct.pack("<i", len(path) // 2) + path
        write(sid / f"$IAB{n}.mp4", raw)
        write(sid / f"$RAB{n}.mp4", b"x")
    s = recyclebin.summary([str(tmp_path)])
    assert s["count"] == 2 and s["size"] == 3500


# ---------- space Windows manages ----------
@win_only
def test_insights_explain_and_never_clean(monkeypatch):
    from clenova.core import winspace
    monkeypatch.setattr(winspace, "measure_many", lambda paths: {p: (123, 1) for p in paths})
    ins = winspace.find_insights(include_bin=False)
    keys = {i.key for i in ins}
    assert {"windows_update", "restore_points"} <= keys
    for i in ins:
        assert i.how and i.what
        assert i.action in (None, "empty_bin")                         # nothing Clenova deletes itself
        assert i.tool is None or i.tool in winspace.TOOLS


def test_open_tool_only_whitelisted(monkeypatch):
    from clenova.core import winspace
    opened = []
    monkeypatch.setattr(os, "startfile", opened.append, raising=False)
    assert not winspace.open_tool("cmd /c del C:\\")
    assert not winspace.open_tool("calc")
    assert opened == []


def test_desktop_copy_text_rejects_non_commands():
    from clenova.desktop.api import Api
    api = Api()
    assert api.copy_text("x" * 5000) is False
    assert api.copy_text("pówer") is False
    assert api.copy_text(None) is False
