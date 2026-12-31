"""Phase 2 - Duplicate finder: a funnel from cheap checks to expensive ones.

  1. same size?            free  (we already have it from the scan)
  2. same partial hash?    cheap (first + last 64 KB only)
  3. same SHA-256?         full read, only for files that survived 1 and 2

Two files are only reported if their full SHA-256 matches.
Hard links (same file on disk under two names) are collapsed first, because
deleting one frees nothing.
"""
from __future__ import annotations

import hashlib
import os
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Callable, Iterable

from clenova.core.models import FileInfo
from clenova.core.paths import long_path

CHUNK = 64 * 1024
HASH_THREADS = 6
BIG_SCAN = 200_000      # files
ProgressFn = Callable[[str, int, int], None]  # (stage, done, total)


@dataclass(slots=True)
class DuplicateGroup:
    size: int
    sha256: str
    files: list[FileInfo]

    @property
    def wasted(self) -> int:
        return self.size * (len(self.files) - 1)

    def keeper(self) -> FileInfo:
        """The copy we keep: oldest modified, then shortest path."""
        return min(self.files, key=lambda f: (f.mtime, len(f.path), f.path))

    def extras(self) -> list[FileInfo]:
        k = self.keeper()
        return [f for f in self.files if f is not k]


@dataclass(slots=True)
class DupeStats:
    files_in: int = 0
    same_size: int = 0        # files that share their size with another file
    same_partial: int = 0     # ...and also share the partial hash
    confirmed: int = 0        # ...and also share the full SHA-256
    bytes_fully_hashed: int = 0
    errors: list[tuple[str, str]] = field(default_factory=list)


def partial_hash(path: str, size: int) -> str:
    h = hashlib.blake2b(digest_size=16)
    with open(long_path(path), "rb") as f:
        h.update(f.read(CHUNK))
        if size > 2 * CHUNK:
            f.seek(-CHUNK, os.SEEK_END)
            h.update(f.read(CHUNK))
    return h.hexdigest()


def full_hash(path: str) -> str:
    h = hashlib.sha256()
    with open(long_path(path), "rb") as f:
        while chunk := f.read(1024 * 1024):  # 1 MB at a time: a 20 GB file never sits in RAM
            h.update(chunk)
    return h.hexdigest()


def _groups_of_two_plus(buckets: dict) -> list[list[FileInfo]]:
    return [g for g in buckets.values() if len(g) >= 2]


def auto_min_size(file_count: int) -> int:
    """A whole drive has 100,000s of tiny same-size files: opening them all takes many minutes
    and frees almost nothing. So on very big scans, start at 100 KB."""
    return 100 * 1024 if file_count > BIG_SCAN else 1024


def no_dupe_zones(junk_items: Iterable = ()) -> set[str]:
    """Folders where a "duplicate" is not worth reporting:
      - Windows, Program Files, ProgramData: Clenova never cleans there anyway
      - junk folders (node_modules...): listed as a whole under Junk; removing single files breaks them
    """
    from clenova.core.safety import protected_roots
    return protected_roots() | {os.path.normcase(j.path) for j in junk_items if j.is_dir}


def _outside(files: list[FileInfo], zones: set[str]) -> list[FileInfo]:
    known: dict[str, bool] = {}   # folder -> is it inside a zone? (each folder is worked out once)

    def inside(d: str) -> bool:
        if d not in known:
            parent = os.path.dirname(d)
            known[d] = os.path.normcase(d) in zones or (parent != d and inside(parent))
        return known[d]
    return [f for f in files if not inside(os.path.dirname(f.path))]


def _batches(groups: list[list[FileInfo]], files_per_batch: int):
    batch, n = [], 0
    for g in groups:
        batch.append(g)
        n += len(g)
        if n >= files_per_batch:
            yield batch
            batch, n = [], 0
    if batch:
        yield batch


def _try(fn, *args):
    try:
        return fn(*args), None
    except OSError as e:
        return None, e.strerror or type(e).__name__


def find_duplicates(
    files: Iterable[FileInfo],
    min_size: int = 1,
    on_progress: ProgressFn | None = None,
    on_group: Callable[[DuplicateGroup], None] | None = None,  # called the moment a group is proven
    skip: set[str] = frozenset(),                              # folders to leave out, see no_dupe_zones()
) -> tuple[list[DuplicateGroup], DupeStats]:
    files = [f for f in files if f.size >= min_size]
    if skip:
        files = _outside(files, skip)
    stats = DupeStats(files_in=len(files))
    pool = ThreadPoolExecutor(HASH_THREADS)   # reading files is mostly waiting for the disk
    try:
        return _funnel(files, stats, pool, on_progress, on_group)
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


def _funnel(files, stats: DupeStats, pool: ThreadPoolExecutor, on_progress, on_group):
    # Stage 1: size (already known from the scan, so no disk access)
    by_size: dict[int, list[FileInfo]] = defaultdict(list)
    for f in files:
        by_size[f.size].append(f)
    same_size = _groups_of_two_plus(by_size)
    total = sum(len(g) for g in same_size)
    # Most possible waste first. Stages 2 and 3 run batch by batch, so on a full drive
    # the big duplicates show up within seconds, not after every small file was read.
    same_size.sort(key=lambda g: g[0].size * (len(g) - 1), reverse=True)

    # Hard links (same device + inode = same bytes on disk) are collapsed: deleting one frees nothing.
    def look(f: FileInfo):
        st = os.stat(long_path(f.path))
        return ((st.st_dev, st.st_ino) if st.st_ino else (0, id(f))), partial_hash(f.path, f.size)

    groups: list[DuplicateGroup] = []
    done = 0
    for batch in _batches(same_size, 64):
        # Stage 2: partial hash
        answers = pool.map(lambda f: _try(look, f), [f for g in batch for f in g])
        survivors: list[list[FileInfo]] = []
        for group in batch:
            seen: set = set()
            by_partial: dict[str, list[FileInfo]] = defaultdict(list)
            for f in group:
                got, err = next(answers)
                done += 1
                if err:
                    stats.errors.append((f.path, err))
                elif got[0] not in seen:
                    seen.add(got[0])
                    by_partial[got[1]].append(f)
                if on_progress:
                    on_progress("partial", done, total)
            if len(seen) >= 2:
                stats.same_size += len(seen)
                survivors += _groups_of_two_plus(by_partial)
        stats.same_partial += sum(len(g) for g in survivors)

        # Stage 3: full SHA-256
        answers = pool.map(lambda f: _try(full_hash, f.path), [f for g in survivors for f in g])
        for group in survivors:
            by_full: dict[str, list[FileInfo]] = defaultdict(list)
            for f in group:
                digest, err = next(answers)
                if err:
                    stats.errors.append((f.path, err))
                else:
                    by_full[digest].append(f)
                    stats.bytes_fully_hashed += f.size
                if on_progress:
                    on_progress("full", done, total)
            for digest, same in by_full.items():
                if len(same) >= 2:
                    g = DuplicateGroup(same[0].size, digest, sorted(same, key=lambda f: f.path))
                    groups.append(g)
                    if on_group:
                        on_group(g)
    stats.confirmed = sum(len(g.files) for g in groups)

    groups.sort(key=lambda g: g.wasted, reverse=True)
    return groups, stats
