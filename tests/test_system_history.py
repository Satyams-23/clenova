"""System cleanup leaves a record in History - and only a record."""
import os

from typer.testing import CliRunner

from clenova.cli import app
from clenova.core import Target, Vault, admin
from conftest import write
from test_desktop_api import _api_with_events, _wait


def _res(id, ok=True, freed=0, deleted=0, skipped=0, error=""):
    return {"id": id, "name": admin.BY_ID[id].name, "ok": ok, "freed": freed, "deleted": deleted,
            "skipped": skipped, "error": error}


TEMP = _res("system_temp", freed=5000, deleted=3, skipped=14)
FAILED = _res("update_cache", ok=False, error="busy")


def _clean(monkeypatch, *results, error=""):
    monkeypatch.setattr(admin, "clean", lambda ids, on_progress=None: {
        "ok": not error, "error": error, "freed": sum(r["freed"] for r in results), "results": list(results)})
    api, events = _api_with_events()
    assert api.admin_clean(["system_temp"])["ok"]
    _wait(events, "admin_done")
    return api


def test_each_done_task_is_one_deleted_line(monkeypatch):
    api = _clean(monkeypatch, TEMP, FAILED)
    h = api.history()
    [op] = h["ops"]
    [i] = op["items"]                                  # the failed task deleted nothing: no line
    assert (i["name"], i["size"], i["skipped"], i["state"], i["method"]) == \
        ("Windows temp folder", 5000, 14, "deleted", "admin")
    assert not (i["open"] or i["live"] or i["old"] or i["there"] or i["conflict"])
    assert h["canUndo"] is False and h["vaultSize"] == h["binSize"] == h["vaultCount"] == 0


def test_two_runs_are_two_lines(monkeypatch):
    _clean(monkeypatch, TEMP)
    api = _clean(monkeypatch, TEMP)
    items = [i for o in api.history()["ops"] for i in o["items"]]
    assert len(items) == 2 and not any(i["old"] for i in items)


def test_declined_prompt_leaves_no_line(monkeypatch):
    assert _clean(monkeypatch, error="You chose No").history()["ops"] == []


def test_undo_restore_and_purge_skip_it(tmp_path, monkeypatch):
    """Undo right after a System cleanup still brings back the last real clean."""
    f = write(tmp_path / "x.bin", b"x" * 50)
    v = Vault(use_recycle_bin=False)
    v.move([Target(f, 50, os.stat(f).st_mtime, False, "t")])
    api = _clean(monkeypatch, TEMP)
    assert [i["original"] for i in v.undo().items] == [f] and os.path.exists(f)
    key = tuple(api.history()["ops"][0]["items"][0]["key"])
    assert v.restore([key]).items == [] and v.purge([key]).items == [] and not v.can_undo()
    assert v.refresh()[1]["items"][0]["state"] == "deleted"
    assert v.forget_finished() == 2 and v.refresh() == []


def test_history_write_problem_still_shows_the_result(monkeypatch):
    monkeypatch.setattr(Vault, "log_system", lambda self, r: (_ for _ in ()).throw(OSError("disk full")))
    _clean(monkeypatch, TEMP)


def test_cli_saves_and_lists_it(monkeypatch):
    monkeypatch.setattr(admin, "list_tasks", lambda: [])
    monkeypatch.setattr(admin, "clean", lambda ids, on_progress=None: {
        "ok": True, "error": "", "freed": 5000, "results": [TEMP]})
    run = CliRunner().invoke
    assert run(app, ["sysclean", "system_temp", "--go", "--yes"]).exit_code == 0
    out = run(app, ["history", "-i"], env={"COLUMNS": "200"}).output
    assert "permanent" in out and "Windows temp" in out
