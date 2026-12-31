"""The desktop bridge (clenova/desktop/api.py) without a window: events are captured instead of sent."""
import os
import time

from clenova.desktop.api import Api


def _api_with_events():
    api = Api()
    events = []
    api._emit = events.append
    return api, events


def _wait(events, kind, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        if any(e["type"] == kind for e in events):
            return [e for e in events if e["type"] == kind]
        time.sleep(0.02)
    raise AssertionError(f"no {kind} event; got {[e['type'] for e in events]}")


def test_staged_events_then_clean_and_undo(tree):
    api, events = _api_with_events()
    assert api.start_scan(tree, {"system": False})["ok"]
    _wait(events, "dupes_done")
    order = [e["type"] for e in events if e["type"] in ("start", "scan", "dupe_group", "dupes_done")]
    assert order[0] == "start" and order[1] == "scan" and order[-1] == "dupes_done"
    assert order.index("scan") < order.index("dupe_group")       # tabs before duplicates

    scan = next(e for e in events if e["type"] == "scan")
    assert {os.path.basename(j["path"]) for j in scan["junk"]} >= {"node_modules", "__pycache__", "Thumbs.db"}
    assert scan["children"] and scan["children"][0]["size"] >= scan["children"][-1]["size"]

    nm = os.path.join(tree, "app", "node_modules")
    copy = next(f["path"] for e in events if e["type"] == "dupe_group" for f in e["group"]["files"] if not f["keep"])
    plan = api.plan([nm, copy, "C:\\not\\scanned\\anything"])     # unknown paths are ignored
    assert plan["count"] == 2 and set(plan["tabs"]) == {"Junk", "Duplicates"}

    assert api.clean([nm, copy])["ok"]
    done = _wait(events, "clean_done")[0]["result"]
    assert done["count"] == 2 and not os.path.exists(nm) and not os.path.exists(copy)

    h = api.history()
    assert h["ops"][0]["state"] == "cleaned" and h["ops"][0]["count"] == 2 and h["canUndo"]
    items = h["ops"][0]["items"]
    assert all(i["live"] and i["state"] == "in_bin" for i in items)

    # restore just one item from History, then delete the other for good
    first, second = items[0]["key"], items[1]["key"]
    r = api.restore([first])
    assert r["ok"] and r["count"] == 1
    r = api.purge([second])
    assert r["ok"] and r["count"] == 1
    h = api.history()
    assert [i["state"] for i in h["ops"][0]["items"]] == ["restored", "deleted"]
    assert not h["canUndo"] and h["ops"][0]["liveCount"] == 0
    assert not api.undo()["ok"]


def test_keeper_cannot_be_cleaned(tree):
    api, events = _api_with_events()
    api.start_scan(tree, {"system": False})
    _wait(events, "dupes_done")
    keep = next(f["path"] for e in events if e["type"] == "dupe_group" for f in e["group"]["files"] if f["keep"])
    assert api.plan([keep])["count"] == 0
    assert not api.clean([keep])["ok"]
    assert os.path.exists(keep)


def test_children_and_bad_folder(tree):
    api, events = _api_with_events()
    assert not api.start_scan(os.path.join(tree, "nope"))["ok"]
    api.start_scan(tree, {"system": False})
    _wait(events, "scan")
    kids = api.children(os.path.join(tree, "photos"))
    assert {k["name"] for k in kids} == {"a.jpg", "b.jpg", "copy"}


def test_site_link_opens_only_our_fixed_address(monkeypatch):
    opened = []
    monkeypatch.setattr("clenova.desktop.api.webbrowser.open", lambda url: opened.append(url) or True)
    assert Api().open_site() and opened == ["https://www.confuse-coder.site"]
