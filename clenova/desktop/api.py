"""The bridge between the React UI and the Clenova engine.

Every public method here is callable from JavaScript as `await window.pywebview.api.<name>(...)`.
Slow work (scan, duplicates, cleaning) runs in a background thread and reports back by
pushing events into the page: `window.clenovaEvent({type: ..., ...})`.

The UI only ever sends PATHS back for cleaning. The scan-time Target objects (with the
size/mtime seen at scan time) stay here, so the safety re-check always compares against
what the user actually saw - the page can't invent or alter targets.
"""
from __future__ import annotations

import json
import os
import shutil
import string
import subprocess
import threading
import time
import webbrowser
from collections import defaultdict

from clenova import __version__
from clenova.core import (
    Target, Vault, auto_min_size, find_duplicates, find_installers, find_junk, find_system_junk, human,
    no_dupe_zones, scan,
)
from clenova.core import admin, recyclebin, winspace
from clenova.core.systemjunk import app_open, running_processes
from clenova.core.paths import long_path
from clenova.core.safety import last_copies
from clenova.core.vault import Operation
from dataclasses import asdict, replace

MAX_CHILDREN = 300

FILE_TYPES = {
    "Videos": {".mp4", ".mkv", ".mov", ".avi", ".wmv", ".webm", ".m4v", ".flv"},
    "Images": {".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic", ".bmp", ".svg", ".tif", ".tiff", ".raw", ".psd"},
    "Audio": {".mp3", ".wav", ".flac", ".aac", ".m4a", ".ogg"},
    "Documents": {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".txt", ".md", ".csv", ".epub"},
    "Archives & installers": {".zip", ".rar", ".7z", ".gz", ".tar", ".iso", ".msi", ".exe", ".dmg", ".img"},
    "Code & dev": {".js", ".ts", ".tsx", ".jsx", ".py", ".pyc", ".java", ".class", ".jar", ".c", ".cpp", ".h",
                   ".cs", ".go", ".rs", ".json", ".map", ".html", ".css", ".dll", ".so", ".o", ".obj", ".pdb"},
}
_EXT_TO_TYPE = {e: t for t, exts in FILE_TYPES.items() for e in exts}


def _bucket(path: str) -> str:
    return _EXT_TO_TYPE.get(os.path.splitext(path)[1].lower(), "Other")


class Cancelled(Exception):
    pass


SITE = "https://www.confuse-coder.site"


class Api:
    def __init__(self):
        self._window = None          # set by app.py once the window exists (underscore: not exposed to JS)
        self._vault = Vault()
        self._gen = 0
        self._lock = threading.Lock()
        self._result = None
        self._files_by_dir: dict[str, list] = {}
        self._targets: dict[str, Target] = {}
        self._blocked: dict[str, str] = {}
        self._source: dict[str, str] = {}
        self._root = ""
        self._admin_busy = threading.Lock()
        self._stop_clean = threading.Event()
        self._tree_lock = threading.Lock()
        self._dropped: dict[str, dict] = {}   # moved away since the scan: path -> how to put it back in the lists
        self._types: dict[str, list[int]] = {}

    # ------------------------------------------------------------ plumbing
    def _emit(self, event: dict) -> None:
        if self._window is None:
            return
        try:
            self._window.evaluate_js(f"window.clenovaEvent && window.clenovaEvent({json.dumps(event)})")
        except Exception:  # window closing
            pass

    def _rel(self, path: str) -> str:
        try:
            r = os.path.relpath(path, self._root)
        except ValueError:
            return path
        return path if r.startswith("..") else r

    # ------------------------------------------------------------ info
    def get_info(self) -> dict:
        home = os.path.expanduser("~")
        places = [{"name": n, "path": os.path.join(home, n)}
                  for n in ("Downloads", "Desktop", "Documents", "Pictures", "Videos")
                  if os.path.isdir(os.path.join(home, n))]
        places.insert(0, {"name": "Home", "path": home})
        if os.name == "nt":
            for d in string.ascii_uppercase:
                root = f"{d}:\\"
                if os.path.exists(root) and recyclebin.drive_kind(root) in ("fixed", "removable"):
                    places.append({"name": f"Drive {d}:", "path": root})
        return {"version": __version__, "recycleBin": self._vault.use_recycle_bin,
                "home": str(self._vault.home), "places": places}

    def pick_folder(self) -> str | None:
        import webview
        if self._window is None:
            return None
        res = self._window.create_file_dialog(webview.FileDialog.FOLDER)
        return res[0] if res else None

    def reveal(self, path: str) -> bool:
        if not os.path.lexists(path):
            return False
        if os.name == "nt":
            subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
        return True

    # ------------------------------------------------------------ scan (staged)
    def start_scan(self, path: str, options: dict | None = None) -> dict:
        options = options or {}
        if not path or not os.path.isdir(path):
            return {"ok": False, "error": f"Not a folder: {path}"}
        with self._lock:
            self._gen += 1
            gen = self._gen
        threading.Thread(target=self._scan_thread, args=(gen, os.path.abspath(path), options), daemon=True).start()
        return {"ok": True}

    def cancel_scan(self) -> None:
        with self._lock:
            self._gen += 1

    def _scan_thread(self, gen: int, root: str, options: dict) -> None:
        def emit(ev):
            if gen != self._gen:
                raise Cancelled
            self._emit(ev)

        try:
            emit({"type": "start", "root": root})
            t0 = time.perf_counter()
            last = [0.0]

            def progress(n, b):
                if time.perf_counter() - last[0] > 0.15:
                    last[0] = time.perf_counter()
                    emit({"type": "status", "text": f"Scanning… {n:,} files · {human(b)}"})
            result = scan(root, on_progress=progress)
            junk, installers = find_junk(result), find_installers(result)

            self._root, self._result = root, result
            self._files_by_dir = defaultdict(list)
            for f in result.files:
                self._files_by_dir[os.path.dirname(f.path)].append(f)
            self._targets, self._blocked, self._source = {}, {}, {}
            self._dropped = {}

            junk_items = []
            for j in junk:
                self._targets[j.path] = Target(j.path, j.size, j.mtime, j.is_dir, j.rule.category, j.files)
                self._source[j.path] = "Junk"
                junk_items.append(self._item(j.path, j.size, j.is_dir, j.rule.category, j.why, j.selected))
            inst_items = []
            for i in installers:
                self._targets[i.path] = Target(i.path, i.size, i.mtime, False, i.kind)
                self._source[i.path] = "Installers"
                inst_items.append(self._item(i.path, i.size, False, i.kind, i.why, i.selected))

            disk = self._disk()
            exts: dict[str, list[int]] = {}
            for f in result.files:  # what KIND of files fill the folder
                e = _bucket(f.path)
                exts.setdefault(e, [0, 0])
                exts[e][0] += f.size
                exts[e][1] += 1
            self._types = exts
            emit({"type": "scan", "root": root, "total": result.total_size, "files": len(result.files),
                  "disk": disk, "types": self._type_rows(),
                  "folders": len(result.dir_sizes), "errors": len(result.errors),
                  "links": result.skipped_links, "took": round(time.perf_counter() - t0, 2),
                  "cloudFiles": result.cloud_files, "cloudBytes": result.cloud_bytes,
                  "errorsSample": [p for p, _ in result.errors[:6]],
                  "tree": self._node(root), "children": self.children(root),
                  "junk": junk_items, "installers": inst_items})

            if options.get("system", True):
                threading.Thread(target=self._winspace_thread, args=(gen,), daemon=True).start()
                sys_items = []
                for i in find_system_junk(on_progress=lambda name, n, t: emit(
                        {"type": "dupe_status", "text": f"checking {name}…"})):
                    self._targets[i.path] = Target(i.path, i.size, i.mtime, i.is_dir, i.group, i.files, i.apps)
                    self._source[i.path] = "System"
                    if i.blocked_by:
                        self._blocked[i.path] = i.blocked_by
                    it = self._item(i.path, i.size, i.is_dir, i.group, i.why, i.selected)
                    it.update(rel=i.path, blocked=i.blocked_by)
                    sys_items.append(it)
                emit({"type": "system", "items": sys_items})

            last_p = [0.0]

            def dupe_progress(stage, done, total):
                if time.perf_counter() - last_p[0] > 0.15 or done == total:
                    last_p[0] = time.perf_counter()
                    emit({"type": "dupe_progress", "stage": stage, "done": done, "total": total})

            def on_group(g):
                if gen != self._gen:
                    raise Cancelled
                # The search goes on while you clean: leave out what was moved away meanwhile
                alive = [f for f in g.files if os.path.lexists(long_path(f.path))]
                if len(alive) < 2:
                    return
                g = replace(g, files=alive)
                keep = g.keeper()
                files = []
                for f in g.files:
                    is_keep = f is keep
                    if not is_keep:
                        self._targets[f.path] = Target(f.path, f.size, f.mtime, False,
                                                       f"copy of {os.path.basename(keep.path)}",
                                                       copies=tuple(x for x in g.files if x is not f))
                        self._source[f.path] = "Duplicates"
                    files.append({"path": f.path, "rel": self._rel(f.path), "keep": is_keep})
                emit({"type": "dupe_group", "group": {"id": g.sha256[:12], "size": g.size,
                                                      "wasted": g.wasted, "files": files}})

            min_dupe = int(options.get("minDupe") or auto_min_size(len(result.files)))
            _groups, st = find_duplicates(result.files, min_size=min_dupe,
                                          on_progress=dupe_progress, on_group=on_group,
                                          skip=no_dupe_zones(junk))
            emit({"type": "dupes_done", "stats": {
                "filesIn": st.files_in, "sameSize": st.same_size, "samePartial": st.same_partial,
                "confirmed": st.confirmed, "bytesHashed": st.bytes_fully_hashed, "minSize": min_dupe}})
        except Cancelled:
            return
        except Exception as e:  # never leave the UI spinning
            self._emit({"type": "error", "text": f"{type(e).__name__}: {e}"})

    def _winspace_thread(self, gen: int) -> None:
        """Space Windows manages - measured on its own thread (Update cache can be 100k files)."""
        try:
            items = [asdict(i) for i in winspace.find_insights()]
        except Exception as e:
            items = []
            self._emit({"type": "error", "text": f"Windows space check failed: {e}"})
        if gen == self._gen:
            self._emit({"type": "winspace", "items": items,
                        "tools": {k: v[0] for k, v in winspace.TOOLS.items()}})
        try:
            tasks = admin.list_tasks()
        except Exception as e:
            tasks = []
            self._emit({"type": "error", "text": f"System cleanup check failed: {e}"})
        if gen == self._gen:
            self._emit({"type": "admin_tasks", "items": tasks})

    def admin_tasks(self) -> list[dict]:
        """System cleanup: what can be cleaned with admin rights (sizes as far as we can see)."""
        return admin.list_tasks()

    def admin_clean(self, ids: list) -> dict:
        """PERMANENT, behind a Windows UAC prompt. The UI asks first and sends only task ids."""
        chosen = admin.valid_ids(ids or [])
        if not chosen:
            return {"ok": False, "error": "Nothing chosen"}
        if not self._admin_busy.acquire(blocking=False):
            return {"ok": False, "error": "System cleanup is already running"}
        threading.Thread(target=self._admin_thread, args=(chosen,), daemon=True).start()
        return {"ok": True, "count": len(chosen)}

    def _admin_thread(self, ids: list[str]) -> None:
        try:
            r = admin.clean(ids, on_progress=lambda m: self._emit(
                {"type": "admin_progress", "name": m["name"], "done": m["done"], "total": m["total"]}))
        except Exception as e:
            r = {"ok": False, "error": f"{type(e).__name__}: {e}", "freed": 0, "results": []}
        finally:
            self._admin_busy.release()
        try:
            self._vault.log_system(r["results"])
        except (OSError, ValueError) as e:       # the files are gone either way: still show the result
            self._emit({"type": "error", "text": f"Could not write this cleanup to History: {e}"})
        self._emit({"type": "admin_done", "result": r})

    def win_insights(self) -> dict:
        """Re-measure (after emptying the Recycle Bin etc.)."""
        return {"items": [asdict(i) for i in winspace.find_insights()],
                "tools": {k: v[0] for k, v in winspace.TOOLS.items()}}

    def open_site(self) -> bool:
        """Only when the user clicks the link: their own browser opens it, Clenova itself never goes online."""
        return webbrowser.open(SITE)

    def open_tool(self, tool_id: str) -> bool:
        return winspace.open_tool(tool_id)

    def copy_text(self, text: str) -> bool:
        # commands only (ASCII): clip.exe misreads non-ASCII input
        if os.name != "nt" or not isinstance(text, str) or len(text) > 2000 or not text.isascii():
            return False
        try:
            subprocess.run(["clip"], input=text.encode("ascii"), check=True, timeout=5,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            return True
        except (OSError, subprocess.SubprocessError):
            return False

    def empty_recycle_bin(self) -> dict:
        """PERMANENT. The UI asks first."""
        before = recyclebin.summary()
        ok = recyclebin.empty()
        after = recyclebin.summary()
        return {"ok": ok, "freed": max(0, before["size"] - after["size"]),
                "count": before["count"] - after["count"], "left": after["count"]}

    def _item(self, path, size, is_dir, kind, why, selected) -> dict:
        return {"path": path, "rel": self._rel(path), "size": size, "isDir": is_dir,
                "kind": kind, "why": why, "selected": bool(selected), "blocked": None}

    def _node(self, path: str) -> dict:
        r = self._result
        is_dir = path in r.dir_sizes
        size = r.dir_sizes[path] if is_dir else next((f.size for f in self._files_by_dir.get(
            os.path.dirname(path), []) if f.path == path), 0)
        return {"path": path, "name": os.path.basename(path) or path, "size": size, "isDir": is_dir,
                "hasKids": bool(is_dir and (r.dir_children.get(path) or self._files_by_dir.get(path)))}

    def children(self, path: str) -> list[dict]:
        r = self._result
        if r is None:
            return []
        items = [{"path": d, "name": os.path.basename(d), "size": r.dir_sizes[d], "isDir": True,
                  "hasKids": bool(r.dir_children.get(d) or self._files_by_dir.get(d))}
                 for d in r.dir_children.get(path, [])]
        items += [{"path": f.path, "name": os.path.basename(f.path), "size": f.size, "isDir": False,
                   "hasKids": False} for f in self._files_by_dir.get(path, [])]
        items.sort(key=lambda x: x["size"], reverse=True)
        if len(items) > MAX_CHILDREN:
            rest = items[MAX_CHILDREN:]
            items = items[:MAX_CHILDREN] + [{"path": "", "name": f"… {len(rest)} more items",
                                             "size": sum(x["size"] for x in rest), "isDir": False,
                                             "hasKids": False, "more": True}]
        return items

    # ------------------------------------------------------------ keep the lists right without a rescan
    def _disk(self) -> dict | None:
        try:
            du = shutil.disk_usage(self._root)
        except OSError:
            return None
        return {"total": du.total, "used": du.used, "free": du.free,
                "drive": os.path.splitdrive(self._root)[0] or self._root}

    def _type_rows(self) -> list:
        return sorted(([k, v[0], v[1]] for k, v in self._types.items() if v[1] > 0), key=lambda x: -x[1])

    def _shift(self, path: str, size: int, types: dict, sign: int) -> None:
        """Add/subtract an item from every folder above it (up to one that is itself moved away)."""
        d = os.path.dirname(path)
        while d in self._result.dir_sizes:
            self._result.dir_sizes[d] += sign * size
            if d == self._result.root or d in self._dropped:
                break
            d = os.path.dirname(d)
        for k, (b, n) in types.items():
            row = self._types.setdefault(k, [0, 0])
            row[0] += sign * b
            row[1] += sign * n

    def _drop(self, paths: list[str]) -> None:
        r = self._result
        if r is None:
            return
        with self._tree_lock:
            for p in paths:
                if p in self._dropped:
                    continue
                parent, types = os.path.dirname(p), {}
                if p in r.dir_sizes:
                    if p not in r.dir_children.get(parent, []):
                        continue
                    todo, size = [p], r.dir_sizes[p]
                    while todo:
                        d = todo.pop()
                        todo += r.dir_children.get(d, [])
                        for f in self._files_by_dir.get(d, []):
                            t = types.setdefault(_bucket(f.path), [0, 0])
                            t[0] += f.size
                            t[1] += 1
                    r.dir_children[parent].remove(p)
                    file = None
                else:
                    file = next((f for f in self._files_by_dir.get(parent, []) if f.path == p), None)
                    if file is None:   # outside the scanned folder (system caches)
                        self._dropped[p] = {}
                        continue
                    size = file.size
                    types[_bucket(p)] = [size, 1]
                    self._files_by_dir[parent].remove(file)
                self._shift(p, size, types, -1)
                self._dropped[p] = {"size": size, "types": types, "file": file}

    def _undrop(self, paths: list[str]) -> None:
        if self._result is None:
            return
        with self._tree_lock:
            for p in paths:
                was = self._dropped.pop(p, None)
                if not was:
                    continue
                parent = os.path.dirname(p)
                if was["file"]:
                    self._files_by_dir[parent].append(was["file"])
                else:
                    self._result.dir_children[parent].append(p)
                self._shift(p, was["size"], was["types"], 1)

    def _update(self) -> dict | None:
        """The numbers that change when items leave or come back."""
        if self._result is None:
            return None
        with self._tree_lock:
            return {"total": self._result.dir_sizes.get(self._root, 0), "children": self.children(self._root),
                    "disk": self._disk(), "types": self._type_rows()}

    def check_lists(self) -> dict:
        """Listed items that are no longer on the disk (deleted in Explorer, by another app...)."""
        gone = [p for p in list(self._targets) if p not in self._dropped and not os.path.lexists(long_path(p))]
        self._drop(gone)
        # an app was closed or opened since the scan? its cache is free / blocked now
        changed = {}
        caches = [t for t in list(self._targets.values()) if t.apps]
        if caches:
            procs = running_processes()
            for t in caches:
                now = app_open(t.path, t.apps, procs)
                if now != self._blocked.get(t.path):
                    changed[t.path] = now
                    if now:
                        self._blocked[t.path] = now
                    else:
                        self._blocked.pop(t.path, None)
        return {"paths": gone, "update": self._update() if gone else None, "blocked": changed}

    # ------------------------------------------------------------ clean
    def plan(self, paths: list[str]) -> dict:
        chosen = [self._targets[p] for p in paths if p in self._targets and p not in self._blocked]
        held = last_copies(chosen)
        chosen = [t for t in chosen if t.path not in held]
        methods = dict(zip((t.path for t in chosen), self._vault.methods(chosen)))
        by_tab: dict[str, dict] = {}
        to_bin = {"count": 0, "size": 0}
        to_vault = {"count": 0, "size": 0, "reasons": set()}
        for t in chosen:
            tab = by_tab.setdefault(self._source.get(t.path, "Other"), {"count": 0, "size": 0})
            tab["count"] += 1
            tab["size"] += t.size
            method, why = methods[t.path]
            if method == "recycle":
                to_bin["count"] += 1
                to_bin["size"] += t.size
            else:
                to_vault["count"] += 1
                to_vault["size"] += t.size
                to_vault["reasons"].add("many files - fast move" if "files" in why else why)
        to_vault["reasons"] = sorted(to_vault["reasons"])
        return {"count": len(chosen), "size": sum(t.size for t in chosen),
                "tabs": by_tab, "bin": to_bin, "vault": to_vault, "held": list(held)}

    def clean(self, paths: list[str]) -> dict:
        chosen = [self._targets[p] for p in paths if p in self._targets and p not in self._blocked]
        if not chosen:
            return {"ok": False, "error": "Nothing to clean"}
        chosen.sort(key=lambda t: t.size, reverse=True)   # the big space first
        self._stop_clean.clear()
        threading.Thread(target=self._clean_thread, args=(chosen,), daemon=True).start()
        return {"ok": True, "count": len(chosen)}

    def stop_clean(self) -> None:
        """Stop after the current batch; what was moved stays in History and can be put back."""
        self._stop_clean.set()

    def _clean_thread(self, chosen: list[Target]) -> None:
        last = [0.0]

        def progress(n, total, t):
            if time.perf_counter() - last[0] > 0.1:   # thousands of items: don't flood the window
                last[0] = time.perf_counter()
                self._emit({"type": "clean_progress", "done": n, "total": total, "name": os.path.basename(t.path)})
        try:
            op = self._vault.move(chosen, label=f"clean {self._root}", on_item=progress,
                                  should_stop=self._stop_clean.is_set)
            moved = [i["original"] for i in op.items] + [p for p, why in op.blocked if why == "already gone"]
            self._drop(moved)
            self._emit({"type": "clean_done", "paths": moved, "update": self._update(),
                        "result": {**self._op(op), "stopped": self._stop_clean.is_set()}})
        except Exception as e:
            self._emit({"type": "clean_failed", "text": f"Clean failed: {e}"})

    def undo(self) -> dict:
        try:
            op = self._vault.undo()
        except LookupError as e:
            return {"ok": False, "error": str(e)}
        return self._restored(op)

    def _restored(self, op) -> dict:
        back = [i["original"] for i in op.items]
        self._undrop(back)
        return {"ok": True, **self._op(op), "paths": back, "update": self._update()}

    def empty_vault(self) -> dict:
        op = self._vault.empty()
        return {"ok": True, **self._op(op)}

    def restore(self, keys: list) -> dict:
        """keys: [[operation id, item index], ...] chosen in the History list."""
        return self._restored(self._vault.restore([(k[0], int(k[1])) for k in keys]))

    def purge(self, keys: list) -> dict:
        """Delete chosen History items for good (from the vault or the Recycle Bin)."""
        last = [0.0]

        def progress(done, total):
            if time.perf_counter() - last[0] > 0.15:
                last[0] = time.perf_counter()
                self._emit({"type": "purge_progress", "done": done, "total": total})
        op = self._vault.purge([(k[0], int(k[1])) for k in keys], on_progress=progress)
        return {"ok": True, **self._op(op), "update": self._update()}

    def forget_history(self) -> dict:
        """Remove finished records from History. No file is touched."""
        return {"ok": True, "count": self._vault.forget_finished()}

    def history(self) -> dict:
        """Every clean with every item and its REAL status (checked on disk right now)."""
        ops_raw = self._vault.refresh()
        ops = []
        live_size = bin_size = vault_size = 0
        seen: set[str] = set()   # newest clean first: the first line of a path is its present state
        for rec in reversed(ops_raw):
            items = []
            for n, i in enumerate(rec["items"]):
                system = i.get("method") == "admin"
                # every System cleanup is its own event, never "an older story of the same file"
                path_key = f"{rec['id']}:{n}" if system else os.path.normcase(i["original"])
                newer, _ = path_key in seen, seen.add(path_key)
                state = i.get("state", "in_vault")
                live = state in ("in_bin", "in_vault")
                there = not system and os.path.lexists(long_path(i["original"]))
                conflict = live and there
                size = i.get("left", i["size"]) if state == "partial" else i["size"]
                items.append({"key": [rec["id"], n], "path": i["original"], "name": os.path.basename(i["original"]),
                              "size": size, "there": there, "open": live or state == "partial",
                              # an old story: cleaned again later, or restored and gone since
                              "old": not (live or state == "partial") and (newer or (state == "restored" and not there)),
                              "isDir": i.get("is_dir", False), "method": i.get("method", "vault"),
                              "state": state, "live": live, "conflict": conflict,
                              "skipped": i.get("skipped", 0), "note": i.get("note", "")})
                if live:
                    live_size += size
                if live or state == "partial":
                    if i.get("method") == "recycle":
                        bin_size += size
                    else:
                        vault_size += size
            o = Operation(rec["id"], rec["time"], rec["label"], rec["items"])
            ops.append({"id": rec["id"], "time": rec["time"], "label": rec["label"], "items": items,
                        "count": len(items), "size": o.bytes_moved, "state": o.state,
                        "openSize": sum(x["size"] for x in items if x["open"]),
                        "openCount": sum(1 for x in items if x["open"]),
                        "liveCount": sum(1 for x in items if x["live"])})
        vault = self._vault.vault_items()
        return {"ops": ops, "vaultCount": len(vault), "vaultSize": vault_size, "binSize": bin_size,
                "canUndo": any(o["liveCount"] for o in ops), "liveSize": live_size}

    @staticmethod
    def _op(op) -> dict:
        return {"id": op.id, "count": len(op.items), "size": op.bytes_moved,
                "bin": op.count("recycle"), "vault": op.count("vault"),
                "blocked": [[os.path.basename(p), w] for p, w in op.blocked],
                "failed": [[os.path.basename(p), w] for p, w in op.failed]}
