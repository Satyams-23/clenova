"""Phase 4b - Cleaning with real undo.

Default:  send to the Windows Recycle Bin (familiar, and Clenova's undo still works:
          see recyclebin.py for how we find the item again).
Vault:    used ONLY when the Recycle Bin would be risky or slow:
            - the drive has no Recycle Bin (USB / network)  -> Windows would delete for real
            - the item is huge vs the drive                 -> may not fit, Windows may delete for real
            - a clean with more than 100 items              -> recycling takes up to 0.6 s per item
            - a folder with thousands of files               -> recycling takes minutes, a rename takes 1 ms
          The vault is a quarantine folder on the same drive (rename = instant, undo = rename back).
History:  every item is tracked: in_bin / in_vault (restorable) -> restored / deleted / gone,
          or partial (a permanent delete stopped half way: can only be deleted, not restored).
          `refresh()` checks the disk, `restore()` and `purge()` act on chosen items.
          Permanent deletes happen only through purge/empty, which the UIs always confirm first.

Every action is written to history.json right away, so undo always knows where each item went.
"""
from __future__ import annotations

import json
import os
import shutil
import stat
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from clenova.core import recyclebin, safety
from clenova.core.models import Target
from clenova.core.paths import LIMIT, long_path
from clenova.core.systemjunk import app_open, running_processes

MANY_FILES = 5000          # folders with more files than this go to the vault (speed)
MANY_ITEMS = 100          # cleans with more items than this go to the vault (speed)
DELETE_THREADS = 8
BIN_BATCH, VAULT_BATCH = 10, 200   # items moved between two writes of the undo log
HUGE_SHARE = 0.05          # items bigger than 5% of the drive go to the vault (Recycle Bin quota)

# item states
IN_BIN, IN_VAULT, RESTORED, DELETED, GONE = "in_bin", "in_vault", "restored", "deleted", "gone"
PARTIAL = "partial"        # "delete for good" stopped half way: no longer complete, so never restorable
LIVE = (IN_BIN, IN_VAULT)
OPEN = (*LIVE, PARTIAL)    # still takes space on the disk


@dataclass(slots=True)
class Operation:
    id: str
    time: float
    label: str
    items: list[dict] = field(default_factory=list)  # original, stored, info, method, size, is_dir, state
    blocked: list[tuple[str, str]] = field(default_factory=list)
    failed: list[tuple[str, str]] = field(default_factory=list)

    @property
    def bytes_moved(self) -> int:
        return sum(i["size"] for i in self.items)

    @property
    def state(self) -> str:
        states = {i.get("state", IN_VAULT) for i in self.items}
        if states & set(LIVE):
            return "cleaned"
        if states == {RESTORED}:
            return "undone"
        return "finished"

    def count(self, method: str) -> int:
        return sum(1 for i in self.items if i.get("method") == method)


def _long(path: str) -> str:
    """Windows refuses normal paths over 260 characters (deep node_modules); the \\\\?\\ form has no limit."""
    path = os.path.abspath(path)
    return path if os.name != "nt" or path.startswith("\\\\") else "\\\\?\\" + path


def _is_real_dir(path: str) -> bool:
    return os.path.isdir(path) and not os.path.islink(path) and not getattr(os.path, "isjunction", lambda p: False)(path)


def _remove_tree(path: str) -> tuple[int, OSError | None]:
    """Delete `path` for good, also read-only files. Goes on after an error so as much as possible
    is freed. Returns (things removed, first error). Links are removed, never followed."""
    removed, first = 0, None
    if _is_real_dir(path):
        try:
            names = [e.path for e in os.scandir(path)]
        except OSError as e:
            return 0, e
        for p in names:
            n, err = _remove_tree(p)
            removed += n
            first = first or err
        if first:
            return removed, first
        remove = os.rmdir
    else:
        remove = os.rmdir if os.path.isdir(path) else os.remove   # junction / folder link, or file
    try:
        try:
            remove(path)
        except PermissionError:   # read-only (git objects, npm caches...)
            os.chmod(path, stat.S_IWRITE)
            remove(path)
    except FileNotFoundError:
        return removed, None
    except OSError as e:
        return removed, e
    return removed + 1, None


def _force_remove(path: str) -> None:
    err = _remove_tree(_long(path))[1]
    if err:
        raise err


def _size_left(path: str) -> int:
    total, todo = 0, [_long(path)]
    while todo:
        p = todo.pop()
        try:
            if _is_real_dir(p):
                todo += [e.path for e in os.scandir(p)]
            else:
                total += os.lstat(p).st_size
        except OSError:
            pass
    return total


def _remove_all(paths: list[str], on_progress=None) -> dict[str, tuple[int, OSError]]:
    """Delete many items for good, several at a time (deleting is mostly waiting for the disk).
    A big folder is split into its children so one huge node_modules is shared out too.
    Returns only the failures: path -> (things already removed from it, error)."""
    removed: dict[str, int] = dict.fromkeys(paths, 0)
    errors: dict[str, OSError] = {}
    lock, done = threading.Lock(), [0]
    jobs = []
    for p in paths:
        real = _long(p)
        if _is_real_dir(real):
            try:
                jobs += [(p, c.path) for c in os.scandir(real)]
            except OSError:
                pass   # the final pass below reports it
    total = len(jobs) + len(paths)

    def one(job: tuple[str, str]) -> None:
        top, p = job
        n, err = _remove_tree(p)
        with lock:
            removed[top] += n
            if err:
                errors.setdefault(top, err)
            done[0] += 1
            if on_progress:
                on_progress(done[0], total)

    with ThreadPoolExecutor(DELETE_THREADS) as pool:
        list(pool.map(one, jobs))
        list(pool.map(one, [(p, _long(p)) for p in paths if p not in errors]))
    return {p: (removed[p], e) for p, e in errors.items()}


def default_home() -> Path:
    return Path(os.environ.get("CLENOVA_HOME") or Path.home() / ".clenova")


class Vault:
    def __init__(self, home: Path | None = None, use_recycle_bin: bool | None = None):
        self.home = Path(home) if home else default_home()
        self.home.mkdir(parents=True, exist_ok=True)
        self.history_file = self.home / "history.json"
        self.config_file = self.home / "config.json"
        self._busy = threading.RLock()   # one change at a time: History must not judge a half-done delete
        self.use_recycle_bin = recyclebin.supported() if use_recycle_bin is None else use_recycle_bin

    # ---------- config ----------
    def keep_list(self) -> list[str]:
        try:
            return list(json.loads(self.config_file.read_text("utf-8")).get("keep", []))
        except (OSError, ValueError):
            return []

    # ---------- history ----------
    def _load(self) -> list[dict]:
        if not self.history_file.exists():
            return []
        return json.loads(self.history_file.read_text("utf-8"))

    def _save(self, ops: list[dict]) -> None:
        tmp = self.history_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(ops, indent=2), "utf-8")
        os.replace(tmp, self.history_file)  # atomic: a crash never leaves half a file

    def history(self) -> list[Operation]:
        return [Operation(d["id"], d["time"], d["label"], d["items"]) for d in self._load()]

    # ---------- decide where an item goes ----------
    def method_for(self, t: Target) -> tuple[str, str]:
        """('recycle' | 'vault', why)."""
        if not self.use_recycle_bin:
            return "vault", "Recycle Bin not used on this system"
        kind = recyclebin.drive_kind(t.path)
        if kind in ("removable", "network", "cd-rom", "ram disk"):
            return "vault", f"{kind} drive has no Recycle Bin"
        try:
            if t.size > HUGE_SHARE * shutil.disk_usage(t.path).total:
                return "vault", "too big for the Recycle Bin"
        except OSError:
            pass
        if len(t.path) >= LIMIT:
            return "vault", "path too long for the Recycle Bin"
        if t.is_dir and t.files > MANY_FILES:
            return "vault", f"{t.files:,} files - fast move"
        return "recycle", "Recycle Bin"

    def _vault_dir(self, path: str, op_id: str) -> Path:
        """A quarantine folder on the same drive as `path`, so moving is a rename."""
        home_q = self.home / "quarantine"
        home_q.mkdir(exist_ok=True)
        if os.stat(long_path(path)).st_dev == os.stat(home_q).st_dev:
            base = home_q
        else:
            base = Path(Path(path).anchor or "/") / ".clenova-quarantine"
        d = base / op_id
        d.mkdir(parents=True, exist_ok=True)
        return d

    def vault_dirs(self) -> list[str]:
        dirs = {str(self.home)}
        for d in self._load():
            for i in d["items"]:
                if i.get("method") == "vault":
                    dirs.add(os.path.dirname(i["stored"]))
        return sorted(dirs)

    # ---------- clean ----------
    def methods(self, targets: list[Target]) -> list[tuple[str, str]]:
        """Where each item of ONE clean goes. The Recycle Bin needs 0.1-0.6 s per item, so a clean
        with many items goes to the vault: a rename each, seconds instead of an hour."""
        out = [self.method_for(t) for t in targets]
        if sum(m == "recycle" for m, _ in out) > MANY_ITEMS:
            out = [("vault", "many items - fast move") if m == "recycle" else (m, why) for m, why in out]
        return out

    def move(self, targets: list[Target], label: str = "clean", on_item=None, should_stop=None) -> Operation:
        with self._busy:
            return self._move(targets, label, on_item, should_stop)

    def _move(self, targets, label, on_item, should_stop) -> Operation:
        op = Operation(id=time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4], time=time.time(), label=label)
        keep, vdirs = self.keep_list(), self.vault_dirs()
        ops = self._load()
        record = {"id": op.id, "time": op.time, "label": label, "items": op.items}
        logged = False
        held = safety.last_copies(targets)
        work = list(enumerate(zip(targets, self.methods(targets))))

        # Each batch is logged BEFORE it moves (marked pending) and once more after it. So a crash
        # mid-way still leaves an undo record, without rewriting the whole log for every item.
        while work and not (should_stop and should_stop()):
            size = BIN_BATCH if work[0][1][1][0] == "recycle" else VAULT_BATCH
            batch, work = work[:size], work[size:]
            planned: list[tuple[Target, dict]] = []
            # an app may have been opened since the scan
            procs = running_processes() if any(t.apps for _, (t, _m) in batch) else set()
            for n, (t, (method, _why)) in batch:
                if on_item:
                    on_item(n, len(targets), t)
                reason = held.get(t.path) or safety.check(t, keep, vdirs) or app_open(t.path, t.apps, procs)
                if reason:
                    op.blocked.append((t.path, reason))
                    continue
                path = os.path.abspath(t.path)
                item = {"original": path, "size": t.size, "is_dir": t.is_dir, "method": method,
                        "stored": None, "info": None, "state": IN_BIN if method == "recycle" else IN_VAULT,
                        "pending": True}
                if method == "vault":
                    try:
                        item["stored"] = str(self._vault_dir(path, op.id) / f"{n:05d}_{os.path.basename(path)}")
                    except OSError as e:
                        op.failed.append((t.path, e.strerror or str(e)))
                        continue
                planned.append((t, item))
            if not planned:
                continue
            before = len(op.items)
            op.items.extend(i for _, i in planned)
            if not logged:
                ops.append(record)
                logged = True
            self._save(ops)

            to_bin = [i["original"] for _, i in planned if i["method"] == "recycle"]
            landed = recyclebin.recycle_many(to_bin) if to_bin else {}
            done = []
            for t, item in planned:
                try:
                    if item["method"] == "recycle":
                        entry = landed.get(item["original"])
                        if isinstance(entry, OSError):
                            raise entry
                        if entry:
                            item.update(stored=entry.data_path, info=entry.info_path)
                    else:
                        os.rename(long_path(item["original"]), item["stored"])  # open/locked file -> reported, not forced
                except OSError as e:
                    op.failed.append((t.path, e.strerror or str(e)))
                    continue
                del item["pending"]
                done.append(item)
            op.items[before:] = done
            self._save(ops)
        if logged and not op.items:   # nothing moved after all: no empty row in History
            ops.remove(record)
            self._save(ops)
        return op

    # ---------- status: check the DISK, not just the log ----------
    def refresh(self) -> list[dict]:
        """Re-check every live item. If the user emptied the Recycle Bin (or restored from it in
        Windows) the log can't know - so look: still there? -> keep; gone -> mark GONE.
        While a clean or delete is running, the log is returned as it is."""
        if not self._busy.acquire(blocking=False):
            return self._load()
        try:
            return self._refresh()
        finally:
            self._busy.release()

    def _refresh(self) -> list[dict]:
        ops = self._load()
        changed = False
        claimed = {i.get("stored") for d in ops for i in d["items"] if i.get("state", IN_VAULT) in LIVE}
        for rec in ops:
            for item in rec["items"]:
                if item.get("state", IN_VAULT) not in OPEN:
                    continue
                stored = item.get("stored")
                there = bool(stored) and os.path.lexists(stored)
                if item.pop("purging", None):   # Clenova was closed while deleting it for good
                    changed = True
                    item["state"] = PARTIAL if there else DELETED
                    if there:
                        item["left"] = _size_left(stored)
                if item["state"] == PARTIAL and not there:
                    item["state"], changed = DELETED, True
                if item["state"] in (PARTIAL, DELETED):
                    continue
                if item.pop("pending", None):   # Clenova was closed in the middle of this batch
                    changed = True
                    if not (stored and os.path.lexists(stored)) and os.path.lexists(long_path(item["original"])):
                        item["state"] = RESTORED   # it never left its place
                        continue
                if item["method"] == "recycle" and not (stored and os.path.lexists(stored)):
                    entry = recyclebin.find(item["original"], not_before=rec["time"] - 5)
                    if entry and entry.data_path not in claimed:  # never steal another clean's entry
                        item["stored"], item["info"] = entry.data_path, entry.info_path
                        claimed.add(entry.data_path)
                        changed = True
                if not item.get("stored") or not os.path.lexists(item["stored"]):
                    item["state"] = GONE
                    changed = True
        if changed:
            self._save(ops)
        return ops

    def can_undo(self) -> bool:
        return any(i.get("state", IN_VAULT) in LIVE for d in self._load() for i in d["items"])

    # ---------- restore (undo) ----------
    def _restore_item(self, item: dict) -> str | None:
        """Put one item back. Returns an error text, or None on success."""
        orig, stored = item["original"], item.get("stored")
        if os.path.lexists(long_path(orig)):
            return "a new file/folder already exists at the original place"
        if not stored or not os.path.lexists(stored):
            item["state"] = GONE
            return "no longer in the Recycle Bin / vault"
        try:
            if item["method"] == "recycle":
                recyclebin.restore(stored, item.get("info"), orig)
            else:
                os.makedirs(long_path(os.path.dirname(orig)), exist_ok=True)
                os.rename(stored, long_path(orig))
        except OSError as e:
            return e.strerror or str(e)
        item["state"] = RESTORED
        return None

    def restore(self, keys: list[tuple[str, int]]) -> Operation:
        """Restore chosen items: keys are (operation id, item index)."""
        with self._busy:
            return self._restore(keys)

    def _restore(self, keys) -> Operation:
        ops = self.refresh()
        wanted = {(a, int(b)) for a, b in keys}
        op = Operation("restore", time.time(), "restore")
        for rec in ops:
            for n, item in enumerate(rec["items"]):
                if (rec["id"], n) in wanted and item.get("state", IN_VAULT) in LIVE:
                    err = self._restore_item(item)
                    (op.failed.append((item["original"], err)) if err else op.items.append(item))
        self._save(ops)
        self._cleanup_dirs(op.items)
        return op

    def undo(self, op_id: str | None = None) -> Operation:
        """Restore everything still restorable from the last clean (or from `op_id`; a prefix is enough)."""
        ops = self.refresh()
        live = [d for d in ops if any(i.get("state", IN_VAULT) in LIVE for i in d["items"])
                and (op_id is None or d["id"].startswith(op_id))]
        if not live:
            raise LookupError("nothing to undo" if op_id is None else f"no undoable operation {op_id}")
        rec = live[-1]
        keys = [(rec["id"], n) for n, i in enumerate(rec["items"]) if i.get("state", IN_VAULT) in LIVE]
        op = self.restore(keys)
        op.id, op.time, op.label = rec["id"], rec["time"], rec["label"]
        return op

    # ---------- permanent delete (always asked for by the UI first) ----------
    def purge(self, keys: list[tuple[str, int]], on_progress=None) -> Operation:
        """Permanently delete chosen items from the vault OR the Recycle Bin. Frees the space now."""
        with self._busy:
            return self._purge(keys, on_progress)

    def _purge(self, keys, on_progress) -> Operation:
        ops = self.refresh()
        wanted = {(a, int(b)) for a, b in keys}
        op = Operation("purge", time.time(), "delete for good")
        chosen = [i for rec in ops for n, i in enumerate(rec["items"])
                  if (rec["id"], n) in wanted and i.get("state", IN_VAULT) in OPEN]
        for item in chosen:
            item["purging"] = True
        self._save(ops)   # first: if Clenova is closed now, it knows these may be incomplete
        failed = _remove_all([i["stored"] for i in chosen], on_progress)
        for item in chosen:
            del item["purging"]
            removed, err = failed.get(item["stored"], (0, None))
            if err:
                if removed:
                    item["state"] = PARTIAL
                if item["state"] == PARTIAL:
                    item["left"] = _size_left(item["stored"])
                op.failed.append((item["original"], err.strerror or str(err)))
                continue
            if item.get("info"):  # drop the Recycle Bin's info file too
                try:
                    _force_remove(item["info"])
                except OSError:
                    pass   # the item itself is gone; only an empty row stays in the bin window
            item["state"] = DELETED
            op.items.append(item)
        self._save(ops)
        self._cleanup_dirs(op.items)
        return op

    def log_system(self, results: list[dict]) -> None:
        """Note what System cleanup deleted: one line per task, a record only. It is born DELETED, so
        restore, undo and purge never look at it."""
        items = [{"original": r["name"], "stored": None, "info": None, "method": "admin", "size": r["freed"],
                  "is_dir": True, "state": DELETED, "skipped": r.get("skipped", 0), "note": r.get("error", "")}
                 for r in results if r["ok"] or r["freed"] or r.get("deleted")]
        if not items:
            return
        rec_id = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
        with self._busy:
            self._save([*self._load(), {"id": rec_id, "time": time.time(), "label": "System cleanup", "items": items}])

    def forget_finished(self) -> int:
        """Drop restored / deleted / gone items from the log. Records only: no file is touched."""
        with self._busy:
            ops = self.refresh()
            before = sum(len(d["items"]) for d in ops)
            for d in ops:
                d["items"] = [i for i in d["items"] if i.get("state", IN_VAULT) in OPEN]
            ops = [d for d in ops if d["items"]]
            self._save(ops)
            return before - sum(len(d["items"]) for d in ops)

    def vault_items(self) -> list[dict]:
        return [i for d in self._load() for i in d["items"]
                if i.get("method") == "vault" and i.get("state", IN_VAULT) in (IN_VAULT, PARTIAL)]

    def pending(self) -> list[Operation]:
        """Operations that still hold items in the vault."""
        return [o for o in self.history() if any(i.get("state", IN_VAULT) == IN_VAULT for i in o.items)]

    def empty(self) -> Operation:
        """Permanently delete everything in the vault."""
        keys = [(d["id"], n) for d in self._load() for n, i in enumerate(d["items"])
                if i.get("method") == "vault" and i.get("state", IN_VAULT) in (IN_VAULT, PARTIAL)]
        op = self.purge(keys)
        op.id, op.label = "empty", "empty vault"
        return op

    @staticmethod
    def _cleanup_dirs(items: list[dict]) -> None:
        """Remove now-empty per-operation quarantine folders."""
        for d in {Path(i["stored"]).parent for i in items if i.get("method") == "vault" and i.get("stored")}:
            try:
                if d.is_dir() and not any(d.iterdir()):
                    d.rmdir()
            except OSError:
                pass
