"""Phase 1 - Scanner.

Walks a folder tree with a queue and a few threads (no recursion limit on deep trees),
adds every file's size to all of its parent folders, and never follows
symlinks or Windows junctions (they can point back up the tree -> infinite loop,
or point to another drive -> double counting). OneDrive online-only files are counted
separately (cloud_files) - they take no disk space and reading them would download them.
"""
from __future__ import annotations

import os
import queue
import threading
import time
from typing import Callable, Iterable

from clenova.core.models import FileInfo, ScanResult
from clenova.core.paths import long_path

ProgressFn = Callable[[int, int], None]  # (files_seen, bytes_seen)
WORKERS = 8

# OneDrive / cloud "online-only" files: Windows shows their full size but they use no disk.
# Reading one (e.g. to hash it for duplicates) would DOWNLOAD it - so we never count or read them.
_CLOUD_ONLY = 0x00400000 | 0x00040000 | 0x00001000  # RECALL_ON_DATA_ACCESS | RECALL_ON_OPEN | OFFLINE


def is_cloud_only(st: os.stat_result) -> bool:
    return bool(getattr(st, "st_file_attributes", 0) & _CLOUD_ONLY)


def _is_link(entry: os.DirEntry) -> bool:
    if entry.is_symlink():
        return True
    is_junction = getattr(entry, "is_junction", None)  # Python 3.12+
    return bool(is_junction and is_junction())


def _read_folder(folder: str, excluded_names: set[str], excluded_paths: set[str]):
    """One folder -> (folder, subfolders, files, errors, links, cloud_files, cloud_bytes)."""
    subs, files, errors = [], [], []
    links = cloud_n = cloud_b = 0
    try:
        it = os.scandir(long_path(folder))
    except OSError as e:  # permission denied, path too long, vanished...
        return folder, subs, files, [(folder, e.strerror or type(e).__name__)], 0, 0, 0
    with it:
        while True:
            try:
                entry = next(it, None)
            except OSError as e:  # the folder went away while we were listing it
                errors.append((folder, e.strerror or type(e).__name__))
                break
            if entry is None:
                break
            path = os.path.join(folder, entry.name)
            try:
                if _is_link(entry):
                    links += 1
                    continue
                if (excluded_names and entry.name.lower() in excluded_names) or \
                        (excluded_paths and os.path.normcase(path) in excluded_paths):
                    continue
                if entry.is_dir(follow_symlinks=False):
                    subs.append(path)
                elif entry.is_file(follow_symlinks=False):
                    st = entry.stat(follow_symlinks=False)
                    if is_cloud_only(st):
                        cloud_n += 1
                        cloud_b += st.st_size
                    else:
                        files.append(FileInfo(path, st.st_size, st.st_mtime))
            except OSError as e:
                errors.append((path, e.strerror or type(e).__name__))
    return folder, subs, files, errors, links, cloud_n, cloud_b


def scan(
    root: str,
    exclude: Iterable[str] = (),
    on_progress: ProgressFn | None = None,
    workers: int = WORKERS,
) -> ScanResult:
    """Listing a folder is mostly waiting for the disk, so several threads do it at once
    (os.scandir releases Python's GIL while it waits). Only this thread touches the result."""
    root = os.path.abspath(root)
    if not os.path.isdir(root):
        raise NotADirectoryError(root)

    excluded_paths = {os.path.normcase(os.path.abspath(p)) for p in exclude if os.sep in p or "/" in p}
    excluded_names = {p.lower() for p in exclude if os.sep not in p and "/" not in p}

    result = ScanResult(root=root)
    sizes, counts, children = result.dir_sizes, result.dir_counts, result.dir_children
    sizes[root], counts[root], children[root] = 0, 0, []
    todo: queue.SimpleQueue = queue.SimpleQueue()     # folders to read (None = stop)
    done: queue.SimpleQueue = queue.SimpleQueue()     # what was found in them

    def work():
        while (folder := todo.get()) is not None:
            try:
                done.put(_read_folder(folder, excluded_names, excluded_paths))
            except Exception as e:                    # always answer, or scan() would wait forever
                done.put((folder, [], [], [(folder, type(e).__name__)], 0, 0, 0))

    threads = [threading.Thread(target=work, daemon=True) for _ in range(max(1, workers))]
    for t in threads:
        t.start()
    waiting = 1                                       # folders handed out, answer not seen yet
    seen_bytes = 0
    last = time.perf_counter()
    try:
        todo.put(root)
        while waiting:
            folder, subs, files, errors, links, cloud_n, cloud_b = done.get()
            waiting += len(subs) - 1
            for d in subs:
                sizes[d], counts[d], children[d] = 0, 0, []
                todo.put(d)
            children[folder] = subs
            here = sum(f.size for f in files)
            sizes[folder], counts[folder] = here, len(files)
            seen_bytes += here
            result.files += files
            result.errors += errors
            result.skipped_links += links
            result.cloud_files += cloud_n
            result.cloud_bytes += cloud_b
            if on_progress and time.perf_counter() - last > 0.1:
                last = time.perf_counter()
                on_progress(len(result.files), seen_bytes)   # may raise to cancel
    finally:
        while True:                                   # cancelled: drop the folders nobody started
            try:
                todo.get_nowait()
            except queue.Empty:
                break
        for _ in threads:
            todo.put(None)

    # Roll sizes up. A parent is always added before its subfolders, so going backwards
    # means every folder is complete before it is added to its parent.
    for d in reversed(list(sizes)):
        if d != root:
            parent = os.path.dirname(d)
            sizes[parent] += sizes[d]
            counts[parent] += counts[d]

    if on_progress:
        on_progress(len(result.files), seen_bytes)
    return result
