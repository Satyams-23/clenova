from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class FileInfo:
    """One file as it looked at scan time. size+mtime let us detect later changes."""
    path: str
    size: int
    mtime: float


@dataclass(slots=True)
class ScanResult:
    root: str
    files: list[FileInfo] = field(default_factory=list)
    dir_sizes: dict[str, int] = field(default_factory=dict)      # every folder -> total bytes inside
    dir_children: dict[str, list[str]] = field(default_factory=dict)  # folder -> direct subfolders
    dir_counts: dict[str, int] = field(default_factory=dict)     # every folder -> number of files inside
    errors: list[tuple[str, str]] = field(default_factory=list)  # (path, reason) we could not read
    skipped_links: int = 0                                         # symlinks / junctions not followed
    cloud_files: int = 0                                           # OneDrive online-only: not on disk, not counted
    cloud_bytes: int = 0

    @property
    def total_size(self) -> int:
        return self.dir_sizes.get(self.root, 0)

    def top_level(self) -> list[tuple[str, int, bool]]:
        """Direct children of root as (path, size, is_dir), biggest first."""
        items = [(d, self.dir_sizes[d], True) for d in self.dir_children.get(self.root, [])]
        items += [(f.path, f.size, False) for f in self.files if _parent(f.path) == self.root]
        return sorted(items, key=lambda x: x[1], reverse=True)

    def biggest_files(self, n: int = 10) -> list[FileInfo]:
        return sorted(self.files, key=lambda f: f.size, reverse=True)[:n]


@dataclass(frozen=True, slots=True)
class Target:
    """Something the user chose to clean. Size/mtime are the scan-time values for re-checking."""
    path: str
    size: int
    mtime: float
    is_dir: bool
    reason: str
    files: int = 1          # files inside (folders); decides Recycle Bin vs fast vault
    apps: tuple[str, ...] = ()            # programs that own it: not cleaned while one of them is open
    copies: tuple[FileInfo, ...] = ()     # duplicates: the other identical files, one must survive


def _parent(path: str) -> str:
    import os
    return os.path.dirname(path)
