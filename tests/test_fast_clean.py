"""Cleaning thousands of items: fast, crash-safe, stoppable, and never parts of installed apps."""
import os
import threading

import pytest

from clenova.core import Target, Vault, find_junk, safety, scan
from clenova.core import recyclebin
from clenova.core.vault import _long
from conftest import write


def _files(root, n):
    out = []
    for i in range(n):
        p = write(os.path.join(str(root), f"f{i}.tmp"), b"x" * 10)
        st = os.stat(p)
        out.append(Target(p, st.st_size, st.st_mtime, False, "t"))
    return out


def test_many_items_use_the_vault_and_undo(tmp_path):
    ts = _files(tmp_path / "d", 450)
    v = Vault()
    saves = []
    real = v._save
    v._save = lambda ops: (saves.append(1), real(ops))
    op = v.move(ts)
    assert op.count("vault") == 450 and not op.failed
    assert len(saves) <= 6                       # the log is not rewritten for every item
    assert not any("pending" in i for i in v._load()[-1]["items"])
    assert len(v.undo().items) == 450
    assert all(os.path.exists(t.path) for t in ts)


def test_few_items_still_use_the_recycle_bin(tmp_path):
    assert Vault().move(_files(tmp_path / "d", 30)).count("recycle") == 30


def test_stop_keeps_what_was_moved_undoable(tmp_path):
    ts = _files(tmp_path / "d", 450)
    v, seen = Vault(), []
    op = v.move(ts, on_item=lambda n, *_: seen.append(n), should_stop=lambda: len(seen) >= 200)
    assert len(op.items) == 200
    assert sum(os.path.exists(t.path) for t in ts) == 250
    assert len(v.undo().items) == 200


def test_crash_in_the_middle_of_a_batch(tmp_path, monkeypatch):
    ts = _files(tmp_path / "d", 150)
    v, real, n = Vault(), os.rename, [0]

    def rename(a, b):
        n[0] += 1
        if n[0] == 60:
            raise KeyboardInterrupt
        return real(a, b)
    monkeypatch.setattr(os, "rename", rename)
    with pytest.raises(KeyboardInterrupt):
        v.move(ts)
    monkeypatch.setattr(os, "rename", real)
    states = [i["state"] for i in Vault().refresh()[-1]["items"]]
    assert states.count("in_vault") == 59 and states.count("restored") == 91
    Vault().undo()
    assert all(os.path.exists(t.path) for t in ts)


def test_nothing_moved_leaves_no_history_row(tmp_path, monkeypatch):
    ts = _files(tmp_path / "d", 2)
    monkeypatch.setattr(recyclebin, "recycle_many", lambda ps: {p: OSError("locked") for p in ps})
    v = Vault()
    op = v.move(ts)
    assert len(op.failed) == 2 and v._load() == []


def test_purge_reports_half_deleted_folder(tmp_path, monkeypatch):
    """One file in use: the rest goes, the folder is no longer offered for restore, a 2nd try finishes it."""
    d = tmp_path / "big"
    for i in range(40):
        write(d / f"sub{i}" / "a.txt", b"x" * 10)
    v = Vault(use_recycle_bin=False)
    v.move([Target(str(d), 400, 0, True, "t"), *_files(tmp_path / "d", 5)])
    real = os.remove

    def remove(p):
        if p.endswith(os.path.join("sub7", "a.txt")):
            raise OSError(32, "in use")
        real(p)
    monkeypatch.setattr(os, "remove", remove)
    op = v.empty()
    assert len(op.items) == 5 and len(op.failed) == 1
    item = v._load()[0]["items"][0]
    assert item["state"] == "partial" and item["left"] == 10 and "purging" not in item
    assert not v.can_undo()
    with pytest.raises(LookupError):
        v.undo()
    monkeypatch.setattr(os, "remove", real)
    assert len(v.empty().items) == 1
    assert {i["state"] for i in v._load()[0]["items"]} == {"deleted"} and v.vault_items() == []


def test_locked_file_that_lost_nothing_stays_restorable(tmp_path, monkeypatch):
    ts = _files(tmp_path / "d", 1)
    v = Vault(use_recycle_bin=False)
    v.move(ts)
    real = os.remove
    monkeypatch.setattr(os, "remove", lambda p: (_ for _ in ()).throw(OSError(32, "in use")))
    assert v.empty().failed
    monkeypatch.setattr(os, "remove", real)
    assert len(v.undo().items) == 1 and os.path.exists(ts[0].path)


def test_purge_deletes_paths_over_260_characters(tmp_path):
    d = tmp_path / "node_modules"
    deep = _long(os.path.join(str(d), *["a" * 60] * 6))
    os.makedirs(deep)
    with open(os.path.join(deep, "x.js"), "wb") as f:
        f.write(b"x")
    assert len(deep) > 300
    v = Vault(use_recycle_bin=False)
    v.move([Target(str(d), 1, 0, True, "t")])
    op = v.empty()
    assert len(op.items) == 1 and not op.failed and not os.path.exists(op.items[0]["stored"])


def test_junctions_are_removed_not_followed(tmp_path):
    if os.name != "nt":
        pytest.skip("Windows junctions")
    import _winapi
    keep = write(tmp_path / "real" / "keep.txt")
    d = tmp_path / "node_modules"
    os.makedirs(d)
    _winapi.CreateJunction(str(tmp_path / "real"), str(d / "link"))
    v = Vault(use_recycle_bin=False)
    v.move([Target(str(d), 1, 0, True, "t")])
    assert not v.empty().failed and os.path.exists(keep)


def test_history_during_a_purge_changes_nothing(tmp_path):
    v = Vault(use_recycle_bin=False)
    v.move(_files(tmp_path / "d", 30))
    seen = []

    def look(done, total):
        t = threading.Thread(target=lambda: seen.append({i["state"] for i in v.refresh()[0]["items"]}))
        t.start()
        t.join()
    v.purge([(v._load()[0]["id"], n) for n in range(30)], on_progress=look)
    assert seen and all(s == {"in_vault"} for s in seen)
    assert {i["state"] for i in v.refresh()[0]["items"]} == {"deleted"}


def test_closed_while_deleting(tmp_path):
    v = Vault(use_recycle_bin=False)
    d = tmp_path / "big"
    write(d / "a.txt", b"12345")
    v.move([Target(str(d), 99, 0, True, "t"), *_files(tmp_path / "d", 1)])
    ops = v._load()
    for i in ops[0]["items"]:
        i["purging"] = True
    os.remove(ops[0]["items"][1]["stored"])
    v._save(ops)
    a, b = Vault().refresh()[0]["items"]
    assert a["state"] == "partial" and a["left"] == 5 and b["state"] == "deleted"


def test_forget_finished_keeps_restorable_items(tmp_path):
    v = Vault(use_recycle_bin=False)
    ts = _files(tmp_path / "d", 3)
    v.move(ts)
    op = v._load()[0]["id"]
    v.restore([(op, 0)])
    v.purge([(op, 1)])
    assert v.forget_finished() == 2
    assert [i["original"] for i in v._load()[0]["items"]] == [ts[2].path]
    assert os.path.exists(ts[0].path) and len(v.undo().items) == 1


def test_lists_and_sizes_follow_a_clean_without_rescan(tree):
    from test_desktop_api import _api_with_events, _wait
    api, events = _api_with_events()
    api.start_scan(tree, {"system": False})
    _wait(events, "dupes_done")
    before = next(e for e in events if e["type"] == "scan")
    nm, db = os.path.join(tree, "app", "node_modules"), os.path.join(tree, "Thumbs.db")
    api.clean([nm, db])
    done = _wait(events, "clean_done")[0]
    assert set(done["paths"]) == {nm, db}
    assert done["update"]["total"] == before["total"] - 8000 - 100
    assert done["update"]["total"] == scan(tree).total_size          # same as a real rescan
    assert "Thumbs.db" not in {c["name"] for c in done["update"]["children"]}
    assert "node_modules" not in {c["name"] for c in api.children(os.path.join(tree, "app"))}
    back = api.undo()
    assert set(back["paths"]) == {nm, db} and back["update"]["total"] == before["total"]
    assert sorted(map(tuple, back["update"]["types"])) == sorted(map(tuple, before["types"]))
    os.remove(db)                                                   # deleted in Explorer
    assert api.check_lists()["paths"] == [db] and api.check_lists()["paths"] == []
    assert sum(e["type"] == "start" for e in events) == 1


def test_installed_apps_are_not_junk(tmp_path, monkeypatch):
    home = tmp_path / "home"
    local, roaming = home / "AppData" / "Local", home / "AppData" / "Roaming"
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.setenv("APPDATA", str(roaming))
    monkeypatch.setenv("TEMP", str(local / "Temp"))
    monkeypatch.setenv("TMP", str(local / "Temp"))
    apps = [local / "Programs" / "Some IDE" / "resources" / "app", home / ".vscode" / "extensions" / "git-graph",
            roaming / "Studio" / "runtime", home / "Desktop" / "Portable" / "resources" / "app"]
    mine = [home / "Desktop" / "site", local / "Temp" / "try"]
    for d in apps + mine:
        write(d / "package.json", "{}")
        write(d / "node_modules" / "x.js", b"x" * 50)
    found = {j.path for j in find_junk(scan(str(home)))}
    assert found == {str(d / "node_modules") for d in mine}
    p = str(apps[0] / "node_modules")
    assert safety.check(Target(p, 50, 0, True, "t")) == "system location"


@pytest.mark.skipif(os.name != "nt", reason="Windows Recycle Bin")
def test_recycle_many_splits_around_a_locked_item(tmp_path, monkeypatch):
    """Windows stops at the first item it can't move; the others must still go."""
    monkeypatch.undo()
    paths = [write(tmp_path / f"{i}.txt") for i in range(8)]
    bad = paths[3]

    def fake(batch):
        for p in batch:
            if p == bad:
                raise OSError(32, "in use")
            os.remove(p)
    monkeypatch.setattr(recyclebin, "send2trash", fake)
    monkeypatch.setattr(recyclebin, "entries", lambda p: [])
    out = recyclebin.recycle_many(paths)
    assert isinstance(out[bad], OSError) and [p for p in paths if os.path.exists(p)] == [bad]


def test_history_shows_each_file_once_with_its_present_state(tmp_path):
    from clenova.desktop.api import Api
    api = Api()
    a, b, c, d = _files(tmp_path / "d", 4)
    v = api._vault

    def clean(*ts):
        return v.move(list(ts)).id
    first = clean(a, b, c, d)
    v.restore([(first, n) for n in range(4)])
    second = clean(a, d)
    v.purge([(second, 0)])                # a: restored, then deleted for good. d: restored, now in the bin
    os.remove(b.path)                     # b: restored, then deleted in Explorer
    new, old = api.history()["ops"]       # c: restored and still there
    assert [(i["state"], i["old"]) for i in new["items"]] == [("deleted", False), ("in_bin", False)]
    assert [(i["state"], i["old"]) for i in old["items"]] == [
        ("restored", True), ("restored", True), ("restored", False), ("restored", True)]


def test_two_copies_still_on_disk_are_both_shown(tmp_path):
    from clenova.desktop.api import Api
    api = Api()
    t = _files(tmp_path / "d", 1)[0]
    api._vault.move([t])
    t = _files(tmp_path / "d", 1)[0]      # the app made it again
    api._vault.move([t])
    items = [i for o in api.history()["ops"] for i in o["items"]]
    assert [(i["open"], i["old"]) for i in items] == [(True, False)] * 2
