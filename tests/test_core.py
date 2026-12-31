import os

import pytest

from clenova.core import Target, Vault, find_duplicates, find_junk, human, parse_size, scan
from clenova.core import safety


# ---------- sizes ----------
def test_sizes():
    assert parse_size("1KB") == 1024
    assert parse_size("1.5 mb") == int(1.5 * 1024**2)
    assert parse_size("42") == 42
    assert human(0) == "0 B"
    assert human(1536) == "1.5 KB"
    with pytest.raises(ValueError):
        parse_size("lots")


# ---------- scanner ----------
def test_scan_sizes_roll_up(tree):
    r = scan(tree)
    total = sum(f.size for f in r.files)
    assert r.total_size == total
    nm = os.path.join(tree, "app", "node_modules")
    assert r.dir_sizes[nm] == 5000 + 3000
    assert r.top_level()[0][0] == os.path.join(tree, "photos")  # biggest child first


def test_scan_excludes_by_name(tree):
    r = scan(tree, exclude=["node_modules"])
    assert not any("node_modules" in f.path for f in r.files)


def test_scan_skips_symlinks(tree, tmp_path):
    link = os.path.join(tree, "loop")
    try:
        os.symlink(tree, link, target_is_directory=True)  # points back to root: infinite loop if followed
    except OSError:
        pytest.skip("no symlink permission on this machine")
    r = scan(tree)
    assert r.skipped_links == 1
    assert not any(f.path.startswith(link) for f in r.files)


# ---------- duplicates ----------
def test_duplicate_funnel(tree):
    r = scan(tree)
    groups, st = find_duplicates(r.files)
    assert len(groups) == 1
    g = groups[0]
    assert {os.path.relpath(f.path, tree) for f in g.files} == {
        os.path.join("photos", "a.jpg"), os.path.join("photos", "copy", "a.jpg")}
    # b.jpg has the same size and same start, but different end -> dropped at partial stage
    assert st.same_size >= 3
    assert st.confirmed == 2
    assert g.wasted == 100 * 1024
    assert len(g.extras()) == 1


def test_duplicates_respect_min_size(tree):
    r = scan(tree)
    groups, _ = find_duplicates(r.files, min_size=1024 * 1024)
    assert groups == []


# ---------- junk ----------
def test_junk_rules_and_markers(tree):
    found = {os.path.relpath(j.path, tree): j for j in find_junk(scan(tree))}
    assert os.path.join("app", "node_modules") in found
    assert os.path.join("app", "node_modules", "x", "node_modules") not in found  # covered by outer
    assert os.path.join("py", "__pycache__") in found
    assert os.path.join("py", "build") in found and not found[os.path.join("py", "build")].rule.selected
    assert os.path.join("app", "src", "build") not in found  # no project marker beside it
    assert "Thumbs.db" in found


# ---------- safety ----------
def _target(path, is_dir=False):
    st = os.stat(path)
    return Target(path, st.st_size, st.st_mtime, is_dir, "test")


def test_safety_blocks_changed_file(tree):
    p = os.path.join(tree, "Thumbs.db")
    t = _target(p)
    assert safety.check(t) is None
    with open(p, "ab") as f:
        f.write(b"edited after scan")
    assert safety.check(t) == "changed since scan"


def test_safety_blocks_keep_list_and_home(tree):
    p = os.path.join(tree, "Thumbs.db")
    assert safety.check(_target(p), keep=[tree]) == "on keep list"
    home = os.path.expanduser("~")
    assert safety.check(Target(home, 0, 0, True, "x")) == "personal folder"


# ---------- clean: Recycle Bin by default, vault for risky items ----------
def test_recycle_and_undo_round_trip(tree, fake_bin):
    nm = os.path.join(tree, "app", "node_modules")
    db = os.path.join(tree, "Thumbs.db")
    v = Vault()
    op = v.move([_target(nm, is_dir=True), _target(db)])
    assert len(op.items) == 2 and not op.blocked and not op.failed
    assert {i["method"] for i in op.items} == {"recycle"}
    assert not os.path.exists(nm) and not os.path.exists(db)
    assert v.history()[-1].state == "cleaned"
    assert v.pending() == []  # nothing in the vault: all in the Recycle Bin

    back = v.undo()
    assert len(back.items) == 2
    assert os.path.exists(os.path.join(nm, "lib", "index.js"))
    assert os.path.exists(db)
    assert v.history()[-1].state == "undone"
    with pytest.raises(LookupError):
        v.undo()


def test_many_files_go_to_vault(tree, monkeypatch):
    monkeypatch.setattr("clenova.core.vault.MANY_FILES", 1)
    nm = os.path.join(tree, "app", "node_modules")
    t = Target(nm, 8000, os.stat(nm).st_mtime, True, "deps", files=2)
    v = Vault()
    assert v.method_for(t)[0] == "vault"
    op = v.move([t])
    assert op.items[0]["method"] == "vault" and len(v.pending()) == 1
    v.undo()
    assert os.path.exists(os.path.join(nm, "lib", "index.js"))


def test_removable_drive_goes_to_vault(tree, monkeypatch):
    monkeypatch.setattr("clenova.core.recyclebin.drive_kind", lambda p: "removable")
    db = os.path.join(tree, "Thumbs.db")
    method, why = Vault().method_for(_target(db))
    assert method == "vault" and "no Recycle Bin" in why


def test_undo_never_overwrites_new_file(tree):
    db = os.path.join(tree, "Thumbs.db")
    v = Vault()
    v.move([_target(db)])
    with open(db, "wb") as f:
        f.write(b"a new file appeared here")
    back = v.undo()
    assert back.items == [] and back.failed
    with open(db, "rb") as f:
        assert f.read() == b"a new file appeared here"


def test_undo_after_user_emptied_bin(tree, fake_bin):
    db = os.path.join(tree, "Thumbs.db")
    v = Vault()
    v.move([_target(db)])
    data, _ = fake_bin.entries[os.path.abspath(db)]
    os.remove(data)  # user emptied the Recycle Bin in Windows
    with pytest.raises(LookupError):  # undo checks the disk first: nothing left to undo
        v.undo()
    assert v.history()[-1].state == "finished"


def test_blocked_item_is_not_moved(tree):
    db = os.path.join(tree, "Thumbs.db")
    t = _target(db)
    with open(db, "ab") as f:
        f.write(b"!")
    op = Vault().move([t])
    assert op.items == [] and op.blocked == [(db, "changed since scan")]
    assert os.path.exists(db)


def test_empty_vault_deletes_only_vault_items(tree):
    db = os.path.join(tree, "Thumbs.db")
    nm = os.path.join(tree, "app", "node_modules")
    v = Vault(use_recycle_bin=False)
    v.move([_target(db), _target(nm, is_dir=True)])
    assert len(v.vault_items()) == 2
    op = v.empty()
    assert len(op.items) == 2 and not op.failed
    assert v.vault_items() == [] and v.history()[-1].state == "finished"
    assert not os.path.exists(db)
    with pytest.raises(LookupError):
        v.undo()


@pytest.mark.real_bin
@pytest.mark.skipif(os.name != "nt", reason="Windows Recycle Bin only")
def test_real_windows_recycle_bin_round_trip(tmp_path):
    """Uses the REAL Recycle Bin, then undoes - leaves nothing behind."""
    from clenova.core import recyclebin
    p = tmp_path / "clenova_real_bin_probe.txt"
    p.write_text("probe")
    v = Vault()
    op = v.move([_target(str(p))])
    try:
        assert op.items[0]["method"] == "recycle" and op.items[0]["info"]
        assert not p.exists()
    finally:
        back = v.undo()
    assert len(back.items) == 1 and p.read_text() == "probe"
    assert recyclebin.find(str(p)) is None  # entry removed from the bin too


# ---------- installers ----------
def test_installers(tmp_path):
    import time
    from clenova.core import find_installers
    from conftest import write
    root = tmp_path / "r"
    old = time.time() - 200 * 86400
    write(root / "Downloads" / "vlc-3.0.20-win64.exe", b"e" * 100)
    write(root / "Downloads" / "photos.zip", b"z" * 50)
    write(root / "Downloads" / "NodeSetup.msi", b"m" * 70)
    write(root / "Tools" / "app.exe", b"a" * 10)                 # a real program: ignored
    write(root / "Tools" / "bundled.msi", b"b" * 70)              # found, but never pre-selected
    write(root / "Work" / "data.zip", b"d" * 30)                  # archive outside Downloads: ignored
    write(root / "Work" / "report.zip", b"r" * (2 * 1024 * 1024))
    os.makedirs(root / "Work" / "report")                         # ...unless already extracted
    # regression: an extracted toolchain inside Downloads is a PROGRAM, not installers
    write(root / "Downloads" / "mingw64" / "bin" / "x86_64-w64-mingw32-gcc-ar.exe", b"g" * 40)
    write(root / "Downloads" / "mingw64" / "tools" / "helper.exe", b"h" * 40)
    write(root / "Downloads" / "mingw64" / "tools" / "runtime.dll", b"d" * 40)
    write(root / "Downloads" / "mingw64" / "share" / "test" / "fixture.zip", b"f" * 40)
    r = scan(str(root))
    # old_days=-1: treat everything as old (Windows creation time can't be faked in a test)
    found = {os.path.basename(i.path): i for i in find_installers(r, old_days=-1)}
    assert set(found) == {"vlc-3.0.20-win64.exe", "photos.zip", "NodeSetup.msi", "bundled.msi", "report.zip"}
    assert found["NodeSetup.msi"].selected            # old installer directly in Downloads
    assert not found["bundled.msi"].selected          # not in Downloads: ask
    assert not found["vlc-3.0.20-win64.exe"].selected  # plain .exe may be portable: never pre-selected
    assert "extracted" in found["report.zip"].why
    fresh = {os.path.basename(i.path): i for i in find_installers(r)}
    assert not fresh["NodeSetup.msi"].selected        # just downloaded: maybe not installed yet


# ---------- system temp & caches ----------
def test_system_junk_locations(tmp_path, monkeypatch):
    import time
    from clenova.core.systemjunk import Location, find_system_junk
    from conftest import write
    temp, cache = tmp_path / "temp", tmp_path / "AppCache"
    write(temp / "old_installer" / "a.bin", b"o" * 500)
    write(temp / "new.tmp", b"n" * 100)
    write(cache / "c1", b"c" * 300)
    old = time.time() - 3 * 86400
    os.utime(temp / "old_installer", (old, old))
    locs = (Location("Temp", (str(temp),), "temp", contents=True, min_age_hours=24),
            Location("App cache", (str(cache),), "cache", apps=("fakeapp.exe",)))

    monkeypatch.setattr("clenova.core.systemjunk.running_processes", lambda: set())
    items = {os.path.basename(i.path): i for i in find_system_junk(locs)}
    assert set(items) == {"old_installer", "AppCache"}  # new.tmp is younger than 24 h
    assert items["old_installer"].size == 500 and items["AppCache"].selected

    monkeypatch.setattr("clenova.core.systemjunk.running_processes", lambda: {"fakeapp.exe"})
    items = {os.path.basename(i.path): i for i in find_system_junk(locs)}
    assert not items["AppCache"].selected and "running" in items["AppCache"].blocked_by


# ---------- history: per-item restore / delete for good / disk check ----------
def test_restore_only_chosen_items(tree):
    nm = os.path.join(tree, "app", "node_modules")
    db = os.path.join(tree, "Thumbs.db")
    v = Vault()
    op = v.move([_target(nm, is_dir=True), _target(db)])
    back = v.restore([(op.id, 1)])                      # only Thumbs.db
    assert len(back.items) == 1 and os.path.exists(db) and not os.path.exists(nm)
    states = [i["state"] for i in v.history()[-1].items]
    assert states == ["in_bin", "restored"]
    assert v.can_undo()
    v.undo()                                            # the rest
    assert os.path.exists(nm) and not v.can_undo()


def test_purge_recycle_bin_item(tree, fake_bin):
    db = os.path.join(tree, "Thumbs.db")
    v = Vault()
    op = v.move([_target(db)])
    data, info = fake_bin.entries[os.path.abspath(db)]
    gone = v.purge([(op.id, 0)])
    assert len(gone.items) == 1 and not os.path.exists(data) and not os.path.exists(info)
    assert v.history()[-1].items[0]["state"] == "deleted" and not v.can_undo()


def test_purge_vault_handles_read_only_files(tree):
    import stat
    nm = os.path.join(tree, "app", "node_modules")
    ro = os.path.join(nm, "lib", "index.js")
    os.chmod(ro, stat.S_IREAD)                          # like git objects / npm cache entries
    v = Vault(use_recycle_bin=False)
    v.move([_target(nm, is_dir=True)])
    op = v.empty()
    assert len(op.items) == 1 and not op.failed
    assert v.vault_items() == []


def test_refresh_marks_items_emptied_outside_clenova(tree, fake_bin):
    db = os.path.join(tree, "Thumbs.db")
    v = Vault()
    v.move([_target(db)])
    data, _ = fake_bin.entries.pop(os.path.abspath(db))
    os.remove(data)                                     # user emptied the Recycle Bin in Windows
    v.refresh()
    assert v.history()[-1].items[0]["state"] == "gone" and not v.can_undo()


def test_restore_refuses_when_original_recreated(tree):
    """Real case: pip recreated its Cache folder after it was cleaned."""
    db = os.path.join(tree, "Thumbs.db")
    v = Vault()
    op = v.move([_target(db)])
    with open(db, "wb") as f:
        f.write(b"recreated by the app")
    back = v.restore([(op.id, 0)])
    assert back.items == [] and "already exists" in back.failed[0][1]
    assert v.history()[-1].items[0]["state"] == "in_bin"  # still restorable/deletable later
