"""Drive the real Textual app with simulated keypresses (headless). Uses the fake Recycle Bin."""
import asyncio
import os
import threading

from textual.widgets import DataTable, TabbedContent, Tree

from clenova.tui import ClenovaApp


async def _settle(app, pilot):
    await app.workers.wait_for_complete()
    await pilot.pause()


def test_tui_select_clean_undo(tree):
    async def scenario():
        app = ClenovaApp(tree, system=False)
        async with app.run_test(size=(120, 40)) as pilot:
            await _settle(app, pilot)

            t = app.query_one("#tree", Tree)
            assert len(t.root.children) >= 4

            jt = app.query_one("#junk-table", DataTable)
            assert jt.row_count == 4  # node_modules, __pycache__, py/build, Thumbs.db
            nm = os.path.join(tree, "app", "node_modules")
            assert nm not in app.selected  # the project was changed today: listed, not ticked
            app.selected.add(nm)
            assert os.path.join(tree, "py", "build") not in app.selected  # "ask" rule

            dupes_extra = [p for p in app.targets if p.endswith("a.jpg")]
            assert len(dupes_extra) == 1 and dupes_extra[0] not in app.selected

            before = len(app.selected)
            await pilot.press("c")
            await pilot.pause()
            await pilot.press("y")
            await _settle(app, pilot)
            assert not os.path.exists(nm)
            last = app.vault.history()[-1]
            assert len(last.items) == before and last.count("recycle") == before

            await pilot.press("u")
            await _settle(app, pilot)
            assert os.path.exists(os.path.join(nm, "lib", "index.js"))
            assert app.vault.history()[-1].state == "undone"

    asyncio.run(scenario())


def test_tui_cancel_moves_nothing(tree):
    async def scenario():
        app = ClenovaApp(tree, system=False)
        async with app.run_test(size=(120, 40)) as pilot:
            await _settle(app, pilot)
            await pilot.press("c")
            await pilot.pause()
            await pilot.press("n")
            await pilot.pause()
            assert os.path.exists(os.path.join(tree, "app", "node_modules"))
            assert app.vault.history() == []

    asyncio.run(scenario())


def test_tabs_fill_before_duplicates_finish(tree, monkeypatch):
    """Junk/Installers/Space must not wait for the slow duplicate search."""
    import clenova.tui as tui
    release = threading.Event()
    real = tui.find_duplicates

    def slow_dupes(*a, **kw):
        release.wait(10)
        return real(*a, **kw)
    monkeypatch.setattr(tui, "find_duplicates", slow_dupes)

    async def scenario():
        app = ClenovaApp(tree, system=False)
        async with app.run_test(size=(120, 40)) as pilot:
            for _ in range(50):  # wait until stage 1 lands
                await pilot.pause(0.05)
                if app.result is not None:
                    break
            assert app.query_one("#junk-table", DataTable).row_count == 4
            assert not app.dupes_done
            assert "…" not in str(app.query_one(TabbedContent).get_tab("junk").label)
            release.set()
            await _settle(app, pilot)
            assert app.dupes_done and len(app.dupe_groups) == 1

    asyncio.run(scenario())
